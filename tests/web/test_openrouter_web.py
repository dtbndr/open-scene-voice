"""Web backend tests for OpenRouter TTS (WS71 slice C): catalog schema, job start/confirm refusal, missing_key, and record reading."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest
from detail_helper import passing
from job_runner_helper import wait_final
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

from scenevoice.synth import OPENROUTER, VOICES
from scenevoice.web import (
    JobContext,
    JobEvents,
    JobRunner,
    PlannedScene,
    RecordRead,
    TimingsRead,
    build_synth_argv,
    child_env,
    common_settings,
    listen_scenes,
    post_job,
    read_record,
    text_witness,
)
from scenevoice.web.cli_argv_prefix import cli_argv_prefix
from scenevoice.web.get_catalog import get_catalog
from scenevoice.web.request import Request


def test_p1_catalog_exposes_openrouter_schema_and_accepts_custom_model_flag(tmp_path):
    # P1: GET /api/catalog derives OpenRouter voices_by_model, default_voices_by_model, and accepts_custom_model
    # from ProviderSpec and sets accepts_custom_model=False on providers without matches_model.
    env = {"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"), "HOME": str(tmp_path)}
    response = get_catalog(env, tools_cache=None)["/api/catalog"]["GET"](Request("GET", "/api/catalog"))
    assert response.status == 200
    providers = json.loads(response.body)["providers"]
    assert list(providers) == ["openrouter", "deepgram", "elevenlabs", "local", "local_http"]

    from scenevoice.markup import model_markup_capabilities

    gemini_models = ["google/gemini-3.8-flash-tts", "google/gemini-3.8-flash-lite-tts"]
    models = [*gemini_models, "fish-audio/s3-pro"]
    assert providers["openrouter"] == {
        "id": "openrouter",
        "models": models,
        "env_names": ["OPENROUTER_API_KEY"],
        "voices": None,
        "cloning_by_model": {"fish-audio/s3-pro": "only"},
        "custom_model_cloning": "both",
        "voices_by_model": {m: list(VOICES) for m in gemini_models},
        "default_voices_by_model": {m: "Leda" for m in gemini_models},
        "accepts_custom_model": True,
        "accepts_instruction": True,
        "installed": None,
        "checking": False,
        "markup_by_model": {
            m: {
                "native_pauses": (caps := model_markup_capabilities(m)).native_pauses,
                "cues": list(caps.cues),
                "spans": list(caps.spans),
            }
            for m in models
        },
    }
    for other_id in ("deepgram", "elevenlabs", "local", "local_http"):
        assert providers[other_id]["accepts_custom_model"] is False
    # Verify derivation from ProviderSpec matches OPENROUTER directly.
    assert providers["openrouter"]["models"] == list(OPENROUTER.models)


@pytest.mark.parametrize(
    ("model", "voice", "instruction"),
    [
        pytest.param("google/gemini-3.8-flash-tts", "Leda", "Warm and steady", id="curated-preset-with-instruction"),
        pytest.param("deepgram/aura-2", "-aura-asteria-en", None, id="custom-slug-dash-voice"),
        pytest.param("openai/gpt-4o-mini-tts", "alloy", "Calm narrator", id="custom-slug-with-instruction"),
    ],
)
def test_p1_post_job_accepts_openrouter_preset_and_custom_slug_with_equals_argv(
    stub_cli, tmp_path, model, voice, instruction
):
    # P1: POST /api/projects/{id}/jobs accepts curated Gemini presets and custom OpenRouter author/slug models
    # with free-form voice and optional instruction, passing --model= / --voice= / --instruction= in equals form.
    bed = JobBed(stub_cli(stdout=PLAN_JSON), tmp_path)
    bed.save_script()
    body = synth_all(
        model=model,
        voice=voice,
        confirm=confirm_for(SCRIPT, model=model),
    )
    if instruction is not None:
        body["instruction"] = instruction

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
        instruction=instruction,
        scene=None,
    )
    assert f"--model={model}" in argv
    assert f"--voice={voice}" in argv
    if instruction is not None:
        assert f"--instruction={instruction}" in argv
    else:
        assert not any(arg.startswith("--instruction=") for arg in argv)


@pytest.mark.parametrize(
    ("kind", "model", "bad_confirm", "expected_status", "expected_kind"),
    [
        pytest.param("synth", "google/gemini-3.8-flash-tts", None, 400, "bad_request", id="preset-missing-confirm"),
        pytest.param(
            "synth",
            "google/gemini-3.8-flash-tts",
            {**confirm_for(SCRIPT, model="google/gemini-3.8-flash-lite-tts")},
            409,
            "changed",
            id="preset-mismatched-model",
        ),
        pytest.param(
            "synth",
            "deepgram/aura-2",
            {**confirm_for(SCRIPT, model="deepgram/aura-2"), "scenes": 99},
            409,
            "changed",
            id="custom-mismatched-scenes",
        ),
        pytest.param(
            "synth",
            "deepgram/aura-2",
            {**confirm_for(SCRIPT, model="deepgram/aura-2"), "characters": 1},
            409,
            "changed",
            id="custom-mismatched-characters",
        ),
        pytest.param(
            "synth",
            "google/gemini-3.8-flash-tts",
            {**confirm_for(SCRIPT, model="google/gemini-3.8-flash-tts"), "revision": "0" * 64},
            409,
            "changed",
            id="preset-stale-revision",
        ),
        pytest.param(
            "synth-scene",
            "google/gemini-3.8-flash-tts",
            {**confirm_for(SCRIPT, bodies=[BODIES[1]], model="deepgram/aura-2")},
            409,
            "changed",
            id="synth-scene-mismatched-model",
        ),
    ],
)
def test_paid_call_without_confirm_openrouter_synth_and_synth_scene_refused(
    stub_cli, tmp_path, kind, model, bad_confirm, expected_status, expected_kind
):
    # Paid call without confirm (P0 named security criterion): OpenRouter synth and synth-scene jobs are refused
    # with 400 bad_request (missing confirm) or 409 changed (stale/mismatched confirm) and start no child.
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
                "voice": "Leda",
                "model": model,
                "instruction": None,
                "alignment": None,
            },
        )
        body = synth_scene(2, confirm=bad_confirm)
    else:
        body = synth_all(model=model, voice="Leda")
        if bad_confirm is None:
            body.pop("confirm", None)
        else:
            body["confirm"] = bad_confirm

    status, err_kind, _ = bed.error(body)
    assert (status, err_kind) == (expected_status, expected_kind)
    assert bed.children() == []


def test_security_key_leak_openrouter_missing_key_surfaces_missing_key_without_leaking_other_key(tmp_path):
    # Named security criterion (key leak) + P1: child_env strips OPENROUTER_API_KEY and ELEVENLABS_API_KEY,
    # and a missing OPENROUTER_API_KEY in the key file surfaces failure kind "missing_key" without leaking
    # another saved key (ELEVENLABS_API_KEY).
    sentinel = "el-secret-sentinel-999"
    stripped = child_env(
        {"OPENROUTER_API_KEY": "sk-or-env-leak", "ELEVENLABS_API_KEY": sentinel, "PATH": "/usr/bin"}
    )
    assert "OPENROUTER_API_KEY" not in stripped
    assert "ELEVENLABS_API_KEY" not in stripped
    assert stripped["PATH"] == "/usr/bin"

    key_file = tmp_path / "keys.env"
    key_file.write_text(f"ELEVENLABS_API_KEY={sentinel}\n", encoding="utf-8")

    # Run the real CLI through JobRunner with an isolated key file (preflight fails before any network call).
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
        handler = post_job(ctx, "p")
        model = "google/gemini-3.8-flash-tts"
        body = synth_all(model=model, voice="Leda", confirm=confirm_for(SCRIPT, model=model))
        resp = handler(Request("POST", "/api/projects/p/jobs", json_body=body))
        assert resp.status == 202

        final = wait_final(runner)
        assert final.state == "failed"
        lookup = runner.lookup(final.run)
        assert lookup is not None and lookup.failure is not None
        assert lookup.failure["kind"] == "missing_key"
        assert sentinel not in str(lookup.failure.get("message", ""))
    finally:
        runner.shutdown()


@pytest.mark.parametrize(
    ("model", "voice", "instruction"),
    [
        pytest.param("google/gemini-3.8-flash-tts", "Leda", "Warm narrator", id="curated-preset"),
        pytest.param("openai/gpt-4o-mini-tts", "alloy", None, id="custom-slug"),
    ],
)
def test_p1_read_record_and_common_settings_support_openrouter_preset_and_custom_slug(
    tmp_path, model, voice, instruction
):
    # P1: read_record and common_settings accept 6-field synth_record.json for curated presets and custom OpenRouter slugs.
    wav = b"wav-bytes"
    write_record(
        tmp_path,
        {
            "ordinal": 1,
            "sha256": sha_of(wav),
            "voice": voice,
            "model": model,
            "instruction": instruction,
            "alignment": None,
        },
    )
    got = read_record(tmp_path, None)
    assert got.state == "ok"
    assert len(got.items) == 1
    assert got.items[0].model == model
    assert got.items[0].voice == voice
    assert got.items[0].instruction == instruction
    assert common_settings(got.items) == {
        "voice": voice,
        "model": model,
        "instruction": instruction,
    }


def test_p1_read_record_supports_openrouter_word_alignment_for_review(tmp_path):
    # P1: read_record accepts WordAlignment for OpenRouter models, feeding text_witness and
    # listen_scenes so fresh OpenRouter word-aligned packs compute listen_scenes == 0.
    model = "fish-audio/s3-pro:free"
    wav1, wav2 = b"wav-1", b"wav-2"
    body1, body2 = "Hello world.", "Second scene."
    write_record(
        tmp_path,
        {
            "ordinal": 1,
            "sha256": sha_of(wav1),
            "voice": "fish-voice-1",
            "model": model,
            "instruction": None,
            "alignment": {
                "text": body1,
                "words": [
                    {"text": "Hello", "start": 0.0, "end": 0.3},
                    {"text": "world.", "start": 0.35, "end": 0.7},
                ],
            },
        },
        {
            "ordinal": 2,
            "sha256": sha_of(wav2),
            "voice": "fish-voice-1",
            "model": model,
            "instruction": None,
            "alignment": {
                "text": body2,
                "words": [
                    {"text": "Second", "start": 0.0, "end": 0.4},
                    {"text": "scene.", "start": 0.45, "end": 0.8},
                ],
            },
        },
    )

    got = read_record(tmp_path, None)
    assert got.state == "ok"
    assert len(got.items) == 2
    assert got.items[0].voice == "fish-voice-1"
    assert got.items[0].characters == body1
    assert got.items[1].characters == body2
    assert common_settings(got.items) == {"voice": "fish-voice-1", "model": model, "instruction": None}

    scenes = (PlannedScene(1, "One", body1), PlannedScene(2, "Two", body2))
    hashes = {1: sha_of(wav1), 2: sha_of(wav2)}
    assert text_witness(scenes[0], got.items[0], hashes[1], TimingsRead("none")) == (True, body1)
    assert text_witness(PlannedScene(1, "One", "Edited."), got.items[0], hashes[1], TimingsRead("none")) == (
        False,
        body1,
    )
    assert listen_scenes(scenes, got, hashes) == 0


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param(
            {
                "ordinal": 1,
                "sha256": sha_of(b"w"),
                "voice": "Leda",
                "model": "google/gemini-3.8-flash-tts",
                "instruction": None,
                "alignment": {
                    "characters": ["H", "i"],
                    "character_start_times_seconds": [0.0, 0.1],
                    "character_end_times_seconds": [0.1, 0.2],
                },
            },
            id="openrouter-character-alignment",
        ),
        pytest.param(
            {
                "ordinal": 1,
                "sha256": sha_of(b"w"),
                "voice": "fish-voice-1",
                "model": "fish-audio/s3-pro:free",
                "instruction": None,
                "alignment": {
                    "text": "Hi",
                    "words": [{"text": "Hi", "start": 0.0, "end": 0.2}],
                    "extra": True,
                },
            },
            id="openrouter-word-alignment-extra-key",
        ),
        pytest.param(
            {
                "ordinal": 1,
                "sha256": sha_of(b"w"),
                "voice": "fish-voice-1",
                "model": "fish-audio/s3-pro:free",
                "instruction": None,
                "alignment": {
                    "text": "Hi",
                    "words": [{"text": "Hi", "start": 0.5, "end": 0.2}],
                },
            },
            id="openrouter-word-alignment-end-before-start",
        ),
        pytest.param(
            {
                "ordinal": 1,
                "sha256": sha_of(b"w"),
                "voice": "aura-2-thalia-en",
                "model": "deepgram-aura-2",
                "instruction": None,
                "alignment": {
                    "text": "Hi",
                    "words": [{"text": "Hi", "start": 0.0, "end": 0.2}],
                },
            },
            id="deepgram-non-null-alignment",
        ),
        pytest.param(
            {
                "ordinal": 1,
                "sha256": sha_of(b"w"),
                "voice": "alloy",
                "model": "local-http",
                "instruction": None,
                "alignment": {
                    "characters": ["H", "i"],
                    "character_start_times_seconds": [0.0, 0.1],
                    "character_end_times_seconds": [0.1, 0.2],
                },
            },
            id="local-http-non-null-alignment",
        ),
    ],
)
def test_p1_read_record_rejects_provider_mismatched_or_malformed_alignment(tmp_path, entry):
    # P1: read_record returns unreadable for malformed WordAlignment, character Alignment on OpenRouter,
    # or any non-null alignment on providers without alignment.
    write_record(tmp_path, entry)
    assert read_record(tmp_path, None) == RecordRead("unreadable")


def test_paid_call_without_confirm_openrouter_fish_s3_pro_custom_voice_refused(stub_cli, tmp_path):
    # Paid call without confirm (P0 named security criterion): POST /api/projects/{id}/jobs refuses
    # unconfirmed paid run for fish-audio/s3-pro + custom:<slug> and starts no child.
    bed = JobBed(stub_cli(stdout=PLAN_JSON), tmp_path)
    bed.save_script()
    body = synth_all(model="fish-audio/s3-pro", voice="custom:alice")
    body.pop("confirm", None)
    status, err_kind, _ = bed.error(body)
    assert (status, err_kind) == (400, "bad_request")
    assert bed.children() == []


def test_p1_read_record_and_common_settings_openrouter_custom_voice_with_alignment(tmp_path):
    # P1: read_record and common_settings round-trip an OpenRouter custom-voice synth_record.json
    # carrying voice_ref_sha256, voice_ref_text, and WordAlignment, and detect drift across scenes.
    model = "fish-audio/s3-pro"
    ref_sha = "a" * 64
    wav1, wav2 = b"wav-1", b"wav-2"
    write_record(
        tmp_path,
        {
            "ordinal": 1,
            "sha256": sha_of(wav1),
            "voice": "custom:alice",
            "model": model,
            "instruction": None,
            "alignment": {
                "text": "Hello world.",
                "words": [
                    {"text": "Hello", "start": 0.0, "end": 0.3},
                    {"text": "world.", "start": 0.35, "end": 0.7},
                ],
            },
            "voice_ref_sha256": ref_sha,
            "voice_ref_text": "Ref transcript.",
        },
        {
            "ordinal": 2,
            "sha256": sha_of(wav2),
            "voice": "custom:alice",
            "model": model,
            "instruction": None,
            "alignment": None,
            "voice_ref_sha256": ref_sha,
            "voice_ref_text": "Ref transcript.",
        },
    )
    got = read_record(tmp_path, None)
    assert got.state == "ok"
    assert len(got.items) == 2
    assert got.items[0].voice_ref_sha256 == ref_sha
    assert got.items[0].voice_ref_text == "Ref transcript."
    assert got.items[0].characters == "Hello world."
    assert common_settings(got.items) == {"voice": "custom:alice", "model": model, "instruction": None}

    # Drift in voice_ref_text across scenes makes common_settings return None.
    write_record(
        tmp_path,
        {
            "ordinal": 1,
            "sha256": sha_of(wav1),
            "voice": "custom:alice",
            "model": model,
            "instruction": None,
            "alignment": None,
            "voice_ref_sha256": ref_sha,
            "voice_ref_text": "Ref transcript.",
        },
        {
            "ordinal": 2,
            "sha256": sha_of(wav2),
            "voice": "custom:alice",
            "model": model,
            "instruction": None,
            "alignment": None,
            "voice_ref_sha256": ref_sha,
            "voice_ref_text": "Changed transcript.",
        },
    )
    got_drift = read_record(tmp_path, None)
    assert got_drift.state == "ok"
    assert common_settings(got_drift.items) is None
