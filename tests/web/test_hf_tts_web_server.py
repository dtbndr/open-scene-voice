"""Web backend tests for Hugging Face TTS (WS65 slice C): fail-closed model_ref, ToolsCache speakers, /api/tools, and /api/catalog."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from detail_helper import passing, put_wavs, sha
from job_runner_helper import make_runner, wait_final
from post_job_helper import BODIES, SCRIPT, WAVS, confirm_for, synth_rest, synth_scene

from scenevoice.tools.hf_tts import HF_TTS_COMMAND
from scenevoice.tools.settings import HF_TTS_MODEL
from scenevoice.web import (
    JobEvents,
    ProjectRoutes,
    RecordItem,
    RecordRead,
    common_settings,
    read_project_facts,
    read_record,
)
from scenevoice.web.get_catalog import get_catalog
from scenevoice.web.job_availability import SETTINGS_DIFFER
from scenevoice.web.register_tools_routes import register_tools_routes
from scenevoice.web.request import Request
from scenevoice.web.running_child import RunningChild
from scenevoice.web.tools_cache import CachedTool, ToolsCache

SHA1 = "1" * 64
SHA2 = "2" * 64


def _hf_entry(ordinal: int, sha256: str, *, model_ref: object = "org/model-a", include_model_ref: bool = True) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "ordinal": ordinal,
        "sha256": sha256,
        "voice": "Vivian",
        "model": "hf-tts",
        "language": None,
        "instruction": None,
        "alignment": None,
    }
    if include_model_ref:
        entry["model_ref"] = model_ref
    return entry


def _child_env(tools_file: Path, keys_file: Path) -> dict[str, str]:
    env = {
        "PATH": "",
        "SCENEVOICE_TOOLS_FILE": str(tools_file),
        "SCENEVOICE_KEYS_FILE": str(keys_file),
    }
    if sys.platform == "win32":
        for key in ("COMSPEC", "SYSTEMROOT"):
            if key in os.environ:
                env[key] = os.environ[key]
    return env


def _make_routes(stub_cli: Any, tmp_path: Path, environ: dict[str, str]) -> tuple[ProjectRoutes, Path, Any]:
    workspace = tmp_path / "ws"
    project = workspace / "p"
    project.mkdir(parents=True, exist_ok=True)
    (project / "script.md").write_bytes(SCRIPT)
    put_wavs(project, {1: WAVS[1]})
    (project / "synth_record.json").write_text(
        json.dumps({"scenes": [_hf_entry(1, sha(WAVS[1]), model_ref="org/model-a")]}),
        encoding="utf-8",
    )
    stub = stub_cli()
    runner = make_runner(stub, tmp_path)
    events = JobEvents()
    plan_runner = passing(BODIES)
    routes = ProjectRoutes(
        root_getter=lambda: workspace,
        run=lambda *a, **k: plan_runner(*a, **k),
        key_file=None,
        launch=lambda *_a: None,
        launch_dir=tmp_path / "launch",
        job_active=lambda: runner.current().state in ("starting", "running", "cancelling"),
        runner=runner,
        events=events,
        environ=environ,
    )
    return routes, project, stub


# --- P0: fail-closed model_ref in read_record & common_settings -------------------------------------------------------


def test_p0_read_record_accepts_valid_hf_tts_model_ref(tmp_path: Path) -> None:
    # P0: read_record parses valid hf-tts model_ref onto RecordItem.model_ref.
    (tmp_path / "synth_record.json").write_text(
        json.dumps({"scenes": [_hf_entry(1, SHA1, model_ref="org/model-a")]}),
        encoding="utf-8",
    )
    assert read_record(tmp_path, None) == RecordRead(
        "ok",
        (RecordItem(1, SHA1, "Vivian", "hf-tts", None, None, None, "org/model-a"),),
    )


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param(_hf_entry(1, SHA1, include_model_ref=False), id="hf-tts-missing-model-ref"),
        pytest.param(_hf_entry(1, SHA1, model_ref="http://example.com/org/repo"), id="hf-tts-invalid-model-ref"),
        pytest.param(
            {
                "ordinal": 1,
                "sha256": SHA1,
                "voice": "Leda",
                "model": "gemini-3.8-flash-tts",
                "language": "en-GB",
                "instruction": None,
                "alignment": None,
                "model_ref": "org/model-a",
            },
            id="non-hf-tts-with-model-ref",
        ),
    ],
)
def test_p0_read_record_fails_closed_on_missing_invalid_or_forbidden_model_ref(tmp_path: Path, entry: dict[str, Any]) -> None:
    # P0: hf-tts requires a valid model_ref; non-hf-tts forbids model_ref.
    (tmp_path / "synth_record.json").write_text(json.dumps({"scenes": [entry]}), encoding="utf-8")
    assert read_record(tmp_path, None) == RecordRead("unreadable")


def test_p0_common_settings_dedups_model_ref_and_omits_it_for_non_hf_tts() -> None:
    # P0: common_settings includes model_ref in dedup (mixed -> None) and emits "model_ref" key only when non-None.
    a1 = RecordItem(1, SHA1, "Vivian", "hf-tts", None, None, None, "org/model-a")
    a2 = RecordItem(2, SHA2, "Vivian", "hf-tts", None, None, None, "org/model-a")
    b2 = RecordItem(2, SHA2, "Vivian", "hf-tts", None, None, None, "org/model-b")
    assert common_settings((a1, a2)) == {
        "voice": "Vivian",
        "model": "hf-tts",
        "language": None,
        "instruction": None,
        "model_ref": "org/model-a",
    }
    assert common_settings((a1, b2)) is None

    gem = RecordItem(1, SHA1, "Leda", "gemini-3.8-flash-tts", "en-GB", None, None)
    assert common_settings((gem,)) == {
        "voice": "Leda",
        "model": "gemini-3.8-flash-tts",
        "language": "en-GB",
        "instruction": None,
    }


# --- P0: read_project_facts fail-closed environ & detail/jobs lockstep ------------------------------------------------


def test_p0_read_project_facts_never_falls_back_to_os_environ_when_environ_is_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # P0 (fail-closed): read_project_facts(..., environ=None) leaves hf_tts_model=None even if os.environ sets it.
    monkeypatch.setenv(HF_TTS_MODEL, "org/from-process-env")
    without_env = read_project_facts(tmp_path, None, "ok", (), None)
    assert without_env.hf_tts_model is None
    with_env = read_project_facts(tmp_path, None, "ok", (), None, {HF_TTS_MODEL: "org/explicit"})
    assert with_env.hf_tts_model == "org/explicit"


def test_p0_hf_tts_detail_and_jobs_allow_rest_and_scene_when_model_ref_matches(stub_cli: Any, tmp_path: Path) -> None:
    # P0 positive control: matching SCENEVOICE_HF_TTS_MODEL opens can.synth.rest, can.synth_scene, and POST jobs.
    routes, _, _ = _make_routes(stub_cli, tmp_path, {HF_TTS_MODEL: "org/model-a"})
    detail = json.loads(routes["/api/projects/p"]["GET"](Request("GET", "/api/projects/p")).body)
    assert detail["can"]["synth"]["rest"] is True
    assert detail["can"]["synth_scene"] is True

    rest_req = synth_rest(BODIES[1:], confirm=confirm_for(SCRIPT, BODIES[1:], model="hf-tts"))
    resp = routes["/api/projects/p/jobs"]["POST"](Request("POST", "/api/projects/p/jobs", json_body=rest_req))
    assert resp.status == 202
    assert wait_final(routes.runner).state == "done"

    scene_req = synth_scene(scene=2, confirm=confirm_for(SCRIPT, [BODIES[1]], model="hf-tts"))
    resp2 = routes["/api/projects/p/jobs"]["POST"](Request("POST", "/api/projects/p/jobs", json_body=scene_req))
    assert resp2.status == 202
    assert wait_final(routes.runner).state == "done"


@pytest.mark.parametrize(
    "environ",
    [
        pytest.param({HF_TTS_MODEL: "org/model-b"}, id="hf-tts-model-changed"),
        pytest.param({}, id="hf-tts-model-unset"),
    ],
)
def test_p0_hf_tts_detail_and_jobs_refuse_rest_and_scene_in_lockstep_when_model_changed_or_unset(
    stub_cli: Any, tmp_path: Path, environ: dict[str, str]
) -> None:
    # P0: GET detail (can.synth.rest / can.synth_scene) and POST jobs (rest / synth-scene) refuse with SETTINGS_DIFFER.
    env = {**environ, "SCENEVOICE_TOOLS_FILE": str(tmp_path / "missing-tools.env")}
    routes, _, stub = _make_routes(stub_cli, tmp_path, env)
    detail = json.loads(routes["/api/projects/p"]["GET"](Request("GET", "/api/projects/p")).body)
    assert detail["can"]["synth"]["rest"] is False
    assert detail["can"]["synth_scene"] is False

    rest_req = synth_rest(BODIES[1:], confirm=confirm_for(SCRIPT, BODIES[1:], model="hf-tts"))
    rest_resp = routes["/api/projects/p/jobs"]["POST"](Request("POST", "/api/projects/p/jobs", json_body=rest_req))
    rest_err = json.loads(rest_resp.body)["error"]
    assert (rest_resp.status, rest_err["kind"], rest_err["message"]) == (409, "not_allowed", SETTINGS_DIFFER)

    scene_req = synth_scene(scene=2, confirm=confirm_for(SCRIPT, [BODIES[1]], model="hf-tts"))
    scene_resp = routes["/api/projects/p/jobs"]["POST"](Request("POST", "/api/projects/p/jobs", json_body=scene_req))
    scene_err = json.loads(scene_resp.body)["error"]
    assert (scene_resp.status, scene_err["kind"], scene_err["message"]) == (409, "not_allowed", SETTINGS_DIFFER)
    assert stub.calls() == []


# --- P1 / security: ToolsCache speakers & /api/catalog dynamic voices -------------------------------------------------


def test_p1_tools_cache_stores_speakers_only_when_available_and_ready(tmp_path: Path) -> None:
    # P1: _record_check_result parses non-empty string list speakers only when available=True; tool_speakers gates on ready.
    cache = ToolsCache(cwd=tmp_path, env={"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})
    dummy_child = RunningChild(proc=None)  # type: ignore[arg-type]

    ready_payload = json.dumps(
        {
            "tools": [
                {
                    "name": HF_TTS_COMMAND,
                    "available": True,
                    "path": "/bin/scenevoice-hf-tts",
                    "message": "ready",
                    "speakers": ["Vivian", "Ryan"],
                }
            ]
        }
    )
    cache._record_check_result(HF_TTS_COMMAND, 0, dummy_child, False, 0, ready_payload)
    assert cache.tool_state(HF_TTS_COMMAND) == "ready"
    assert cache.tool_speakers(HF_TTS_COMMAND) == ("Vivian", "Ryan")

    # Non-ready state must never leak speakers even if a CachedTool carries them.
    with cache._lock:
        cache._tools[HF_TTS_COMMAND] = CachedTool("checking", speakers=("Stale",))
    assert cache.tool_speakers(HF_TTS_COMMAND) is None

    # Non-ready check payload carrying speakers must be ignored (-> None).
    not_ready_payload = json.dumps(
        {
            "tools": [
                {
                    "name": HF_TTS_COMMAND,
                    "available": False,
                    "path": None,
                    "message": "not ready",
                    "speakers": ["Leaked"],
                }
            ]
        }
    )
    cache._record_check_result(HF_TTS_COMMAND, 0, dummy_child, False, 0, not_ready_payload)
    assert cache.tool_speakers(HF_TTS_COMMAND) is None

    # Malformed / empty speakers lists on available=True must be ignored (-> None).
    for bad_speakers in ([], [""], [123], "Vivian"):
        bad_payload = json.dumps(
            {"tools": [{"name": HF_TTS_COMMAND, "available": True, "path": "/bin/x", "message": "ok", "speakers": bad_speakers}]}
        )
        cache._record_check_result(HF_TTS_COMMAND, 0, dummy_child, False, 0, bad_payload)
        assert cache.tool_speakers(HF_TTS_COMMAND) is None


def test_p1_catalog_exposes_hf_tts_dynamic_voices_installed_and_checking_and_preserves_static_providers(tmp_path: Path) -> None:
    # P1: GET /api/catalog exposes hf_tts voices from ToolsCache when ready, None when checking/not ready, and keeps static providers intact.
    cache = ToolsCache(cwd=tmp_path, env={"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})
    handler = get_catalog({}, tools_cache=cache)["/api/catalog"]["GET"]

    not_ready = json.loads(handler(Request("GET", "/api/catalog")).body)["providers"]
    assert not_ready["hf_tts"]["voices"] is None
    assert not_ready["hf_tts"]["installed"] == {"hf-tts": False}
    assert not_ready["hf_tts"]["checking"] is False

    with cache._lock:
        cache._tools[HF_TTS_COMMAND] = CachedTool("ready", path="scenevoice-hf-tts", speakers=("Vivian", "Ryan"))
    ready = json.loads(handler(Request("GET", "/api/catalog")).body)["providers"]
    assert ready["hf_tts"]["voices"] == ["Vivian", "Ryan"]
    assert ready["hf_tts"]["installed"] == {"hf-tts": True}
    assert ready["hf_tts"]["checking"] is False
    # Static-voices local provider (piper) keeps its static voices unaffected by tools_cache.
    assert ready["piper"]["voices"] is not None and "Vivian" not in ready["piper"]["voices"]

    with cache._lock:
        cache._tools[HF_TTS_COMMAND] = CachedTool("checking")
    checking = json.loads(handler(Request("GET", "/api/catalog")).body)["providers"]
    assert checking["hf_tts"]["voices"] is None
    assert checking["hf_tts"]["installed"] == {"hf-tts": False}
    assert checking["hf_tts"]["checking"] is True


# --- P1 / security: PUT /api/tools/SCENEVOICE_HF_TTS_MODEL ------------------------------------------------------------


def test_security_write_outside_workspace_put_hf_tts_model_saves_valid_values_and_triggers_check(tmp_path: Path) -> None:
    # security (write outside workspace) + P1: PUT /api/tools/SCENEVOICE_HF_TTS_MODEL saves valid HF URL, <org>/<repo>,
    # and local absolute path to tools.env (never keys.env) and triggers background check for scenevoice-hf-tts.
    cfg_dir = tmp_path / "cfg"
    tools_file = cfg_dir / "tools.env"
    keys_file = cfg_dir / "keys.env"
    env = _child_env(tools_file, keys_file)
    checked: list[list[str]] = []

    cache = ToolsCache(cwd=tmp_path, env=env)
    cache.start_check = lambda names=None: checked.append(list(names or ()))  # type: ignore[method-assign]
    routes = register_tools_routes(cwd=tmp_path, environ=env, cache=cache)
    handler = routes[f"/api/tools/{HF_TTS_MODEL}"]["PUT"]

    local_dir = tmp_path / "local-model"
    local_dir.mkdir()
    for value in ("https://huggingface.co/org/model-a", "org/model-b", str(local_dir)):
        resp = handler(Request("PUT", f"/api/tools/{HF_TTS_MODEL}", json_body={"value": value}))
        assert resp.status == 200
        assert tools_file.exists() and not keys_file.exists()
        assert sorted(p.name for p in cfg_dir.iterdir()) == ["tools.env"]
    assert checked == [[HF_TTS_COMMAND], [HF_TTS_COMMAND], [HF_TTS_COMMAND]]


@pytest.mark.parametrize(
    "bad_value",
    [
        pytest.param("http://huggingface.co/org/repo", id="http-scheme"),
        pytest.param("../escape", id="dotdot-traversal"),
        pytest.param("\\\\server\\share\\model", id="unc-path"),
        pytest.param("relative/path/extra", id="relative-path"),
    ],
)
def test_security_put_hf_tts_model_rejects_invalid_values_with_400(tmp_path: Path, bad_value: str) -> None:
    # security (path traversal / untrusted host): PUT /api/tools/SCENEVOICE_HF_TTS_MODEL rejects invalid values with 400 and never persists.
    tools_file = tmp_path / "cfg" / "tools.env"
    keys_file = tmp_path / "cfg" / "keys.env"
    env = _child_env(tools_file, keys_file)
    cache = ToolsCache(cwd=tmp_path, env=env)
    routes = register_tools_routes(cwd=tmp_path, environ=env, cache=cache)
    resp = routes[f"/api/tools/{HF_TTS_MODEL}"]["PUT"](
        Request("PUT", f"/api/tools/{HF_TTS_MODEL}", json_body={"value": bad_value})
    )
    assert resp.status == 400
    assert json.loads(resp.body)["error"]["kind"] == "bad_request"
    assert not tools_file.exists()
