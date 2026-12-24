import json
import os
import sys
import threading

import pytest
from detail_helper import (
    FakePlan,
    failing_script,
    passing,
    put_record,
    put_wavs,
    sha,
)
from line_markers_helper import write_timings
from web_http_helper import make_request

from scenevoice.web import CliResult, get_project_detail

BODIES = ["Caf\xe9 one.", "Two \U0001f600 here."]
SCRIPT = b"# One\nCaf\xc3\xa9 one.\n\n# Two\nTwo \xf0\x9f\x98\x80 here.\n"
WAVS = {1: b"wav-one", 2: b"wav-two"}
NO_PROJECT = "That project does not exist."


@pytest.fixture
def launch(tmp_path):
    directory = tmp_path / "launch"
    directory.mkdir(mode=0o700)
    return directory


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "ws"
    (root / "p").mkdir(parents=True)
    return root / "p"


@pytest.fixture
def detail(project, launch):
    def call(run=None, *, job_active=False, key_file=None, project_id="p", environ=None, tools_cache=None):
        env = {"SCENEVOICE_TOOLS_FILE": str(project.parent / "tools.env"), **(environ or {})}
        handler = get_project_detail(
            lambda: project.parent, project_id, key_file, run or passing(BODIES), launch, threading.Lock(), lambda: job_active,
            env, tools_cache,
        )
        response = handler(make_request("GET", f"/api/projects/{project_id}"))
        return response, json.loads(response.body)

    return call


def test_line_markers_audio_seconds_sums_voiced_wav_lengths_and_is_null_when_one_is_unreadable(detail, project):
    # P1 (rule 17, the price estimate): the card's price needs every voiced scene's length; one unreadable header drops it to the call count.
    import io
    import wave

    def wav(seconds):
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(8000)
            out.writeframes(b"\0\0" * int(8000 * seconds))
        return buffer.getvalue()

    voiced_project(project)
    (project / "audio" / "001.wav").write_bytes(wav(2.5))
    partial = detail()[1]
    assert partial["line_markers"]["audio_seconds"] is None  # scene 2 is not a readable WAV
    assert [s["duration_ms"] for s in partial["audio"]["scenes"]] == [2500, None]
    (project / "audio" / "002.wav").write_bytes(wav(1.5))
    both = detail()[1]
    assert both["line_markers"]["audio_seconds"] == 4.0
    assert [s["duration_ms"] for s in both["audio"]["scenes"]] == [2500, 1500]


EMPTY = {
    "script": {"present": False, "ok": False, "revision": None, "problem": None, "scenes": [], "total_characters": 0},
    "audio": {"scenes": [], "extra_ordinals": [], "record": "none", "settings": None},
    "line_markers": {"state": "none", "stale_scenes": [], "listen_scenes": 0, "audio_seconds": 0.0, "hosted_price_usd_per_second": 0.00000333},
    "beats": {"state": "none"},
    "pack": {"manifest": False, "timeline": False},
    "kept_backups": False,
    "can": {
        "synth": {"all": False, "rest": False, "restart": False},
        "synth_scene": False, "align": False, "beats": False, "beats_redo": False, "pack": False,
    },
}


def test_an_unknown_or_invalid_project_is_404_and_runs_no_plan(detail):
    run = passing(BODIES)
    for project_id in ("nope", "Bad_Id"):
        response, body = detail(run, project_id=project_id)
        assert (response.status, body["error"]) == (404, {"kind": "not_found", "message": NO_PROJECT})
    assert run.calls == []


def test_an_empty_project_is_the_whole_shape_with_nothing_set_and_no_plan_run(detail):
    run = passing(BODIES)
    response, body = detail(run)
    assert body.pop("aligner_ready") is False  # an empty environment: no tool on PATH
    assert body.pop("aligner_checking") is False
    assert body.pop("local_http_aligner_ready") is False
    assert body.pop("local_http_aligner_checking") is False
    assert (response.status, response.no_store, body) == (200, True, EMPTY)
    assert run.calls == []


def test_p1_legacy_whisper_cli_does_not_mark_aligner_ready(detail, tmp_path):
    # P1 (wiring): legacy whisper-cli binary and model path are ignored; aligner_ready and aligner_checking stay False.
    from tools_helper import fake_tool, tool_env

    user_bin = tmp_path / "user-bin"
    fake_tool(user_bin, "whisper-cli", "pass")
    model = tmp_path / "ggml-fake.bin"
    model.write_bytes(b"model")
    environ = tool_env(
        {
            "PATH": str(user_bin),
            "SCENEVOICE_WHISPER_MODEL": str(model),
            "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        }
    )
    body = detail(environ=environ)[1]
    assert body["aligner_ready"] is False
    assert body["aligner_checking"] is False


def test_p1_aligner_ready_follows_tools_cache_or_presence_fallback(tmp_path):
    # P1 (Review readiness): aligner_ready follows scenevoice-local asr_ready (or PATH presence when uncached);
    # local_http_aligner_ready follows local-http-asr cache state (or find_local_http_asr presence when uncached).
    from tools_helper import fake_tool, tool_env

    from scenevoice.web.aligner_ready import aligner_ready, local_http_aligner_ready
    from scenevoice.web.tools_cache import CachedTool, ToolsCache

    user_bin = tmp_path / "user-bin"
    fake_tool(user_bin, "scenevoice-local", "pass")
    base_env = {"PATH": str(tmp_path / "empty"), "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}
    starter_env = tool_env({"PATH": str(user_bin), "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})
    asr_env = {**base_env, "SCENEVOICE_LOCAL_HTTP_ASR_URL": "http://127.0.0.1:8001"}
    bad_env = {**base_env, "SCENEVOICE_LOCAL_HTTP_ASR_URL": "http://example.com:8001"}

    assert aligner_ready(base_env) is False
    assert aligner_ready(starter_env) is True
    assert aligner_ready(asr_env) is False
    assert local_http_aligner_ready(base_env) is False
    assert local_http_aligner_ready(asr_env) is True
    assert local_http_aligner_ready(bad_env) is False

    cache = ToolsCache(cwd=tmp_path, env=base_env)
    assert aligner_ready(starter_env, cache) is False  # cache not_ready overrides PATH presence
    assert local_http_aligner_ready(asr_env, cache) is False  # cache not_ready overrides env presence
    with cache._lock:
        cache._tools["scenevoice-local"] = CachedTool("checking")
        cache._tools["local-http-asr"] = CachedTool("checking")
    assert aligner_ready(starter_env, cache) is False
    assert local_http_aligner_ready(asr_env, cache) is False
    with cache._lock:
        cache._tools["scenevoice-local"] = CachedTool("ready", path="/bin/scenevoice-local", asr_ready=True, espeak_ready=False)
        cache._tools["local-http-asr"] = CachedTool("ready", path="http://127.0.0.1:8001")
    assert aligner_ready(base_env, cache) is True
    assert local_http_aligner_ready(base_env, cache) is True


def test_p1_aligner_checking_follows_local_http_asr_cache_state(tmp_path):
    # P1 (Review readiness): aligner_checking follows scenevoice-local; local_http_aligner_checking follows local-http-asr.
    from scenevoice.web.aligner_ready import (
        aligner_checking,
        local_http_aligner_checking,
    )
    from scenevoice.web.tools_cache import CachedTool, ToolsCache

    assert aligner_checking(None) is False
    assert local_http_aligner_checking(None) is False
    cache = ToolsCache(cwd=tmp_path, env={"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})
    assert aligner_checking(cache) is False
    assert local_http_aligner_checking(cache) is False
    with cache._lock:
        cache._tools["scenevoice-local"] = CachedTool("checking")
    assert aligner_checking(cache) is True
    assert local_http_aligner_checking(cache) is False
    with cache._lock:
        cache._tools["scenevoice-local"] = CachedTool("ready", path="/bin/scenevoice-local", asr_ready=True)
        cache._tools["local-http-asr"] = CachedTool("checking")
    assert aligner_checking(cache) is False
    assert local_http_aligner_checking(cache) is True
    with cache._lock:
        cache._tools["local-http-asr"] = CachedTool("ready", path="http://127.0.0.1:8001")
    assert local_http_aligner_checking(cache) is False


def test_p1_project_detail_reflects_aligner_ready_and_checking_states(detail, tmp_path):
    # P1 (Review readiness): GET /api/projects/{id} surfaces both starter and local-http aligner ready/checking states.
    from tools_helper import fake_tool, tool_env

    from scenevoice.web.tools_cache import CachedTool, ToolsCache

    cache = ToolsCache(cwd=tmp_path, env={"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})
    body_not_ready = detail(tools_cache=cache)[1]
    assert (
        body_not_ready["aligner_ready"],
        body_not_ready["aligner_checking"],
        body_not_ready["local_http_aligner_ready"],
        body_not_ready["local_http_aligner_checking"],
    ) == (False, False, False, False)

    with cache._lock:
        cache._tools["scenevoice-local"] = CachedTool("checking")
        cache._tools["local-http-asr"] = CachedTool("checking")
    body_checking = detail(tools_cache=cache)[1]
    assert (
        body_checking["aligner_ready"],
        body_checking["aligner_checking"],
        body_checking["local_http_aligner_ready"],
        body_checking["local_http_aligner_checking"],
    ) == (False, True, False, True)

    with cache._lock:
        cache._tools["scenevoice-local"] = CachedTool("ready", path="/bin/scenevoice-local", asr_ready=True)
        cache._tools["local-http-asr"] = CachedTool("ready", path="http://127.0.0.1:8001")
    body_ready = detail(tools_cache=cache)[1]
    assert (
        body_ready["aligner_ready"],
        body_ready["aligner_checking"],
        body_ready["local_http_aligner_ready"],
        body_ready["local_http_aligner_checking"],
    ) == (True, False, True, False)

    user_bin = tmp_path / "user-bin"
    fake_tool(user_bin, "scenevoice-local", "pass")
    fallback_env = tool_env(
        {
            "PATH": str(user_bin),
            "SCENEVOICE_LOCAL_HTTP_ASR_URL": "http://127.0.0.1:8001",
        }
    )
    body_fallback = detail(environ=fallback_env)[1]
    assert (
        body_fallback["aligner_ready"],
        body_fallback["aligner_checking"],
        body_fallback["local_http_aligner_ready"],
        body_fallback["local_http_aligner_checking"],
    ) == (True, False, True, False)


def test_a_saved_script_gives_scenes_with_code_point_characters_total_and_revision(detail, project):
    (project / "script.md").write_bytes(SCRIPT)
    run = passing(BODIES)
    _, body = detail(run)
    assert [(s["ordinal"], s["title"]) for s in body["script"]["scenes"]] == [(1, "Scene 1"), (2, "Scene 2")]
    assert (body["script"]["present"], body["script"]["ok"], body["script"]["problem"]) == (True, True, None)
    assert [s["characters"] for s in body["script"]["scenes"]] == [len(BODIES[0]), len(BODIES[1])]
    assert body["script"]["total_characters"] == len(BODIES[0]) + len(BODIES[1])
    assert body["script"]["revision"] == sha(SCRIPT) and len(run.calls) == 1


def test_the_revision_changes_when_text_is_edited_without_changing_length_or_scene_count(detail, project):
    (project / "script.md").write_bytes(b"abc one\n")
    first = detail()[1]["script"]["revision"]
    (project / "script.md").write_bytes(b"abd one\n")
    second = detail()[1]["script"]["revision"]
    assert first != second and len(first) == len(second) == 64


def test_a_script_with_a_problem_is_200_with_the_one_problem_and_no_scenes(detail, project):
    (project / "script.md").write_bytes(SCRIPT)
    response, body = detail(failing_script(4, "Scene 2 is empty"))
    assert response.status == 200
    assert body["script"] == {
        "present": True, "ok": False, "revision": sha(SCRIPT), "problem": {"line": 4, "message": "Scene 2 is empty"},
        "scenes": [], "total_characters": 0,
    }
    assert body["can"] == EMPTY["can"]


def test_a_plan_cli_failure_is_502_cli_failed_in_plain_words(detail, project):
    (project / "script.md").write_bytes(SCRIPT)
    response, body = detail(FakePlan(CliResult(-1, "", "", True)))
    assert (response.status, body["error"]["kind"], body["error"]["message"]) == (
        502, "cli_failed", "The script could not be checked just now. Try again.",
    )


@pytest.mark.parametrize(
    ("make", "message", "revision"),
    [
        pytest.param(lambda p: os.symlink(p / "real.md", p / "script.md"), "The script in this project is not an ordinary text file, so it cannot be opened here.", None, id="symlink"),
        pytest.param(lambda p: (p / "script.md").write_bytes(b"x" * (1024 * 1024 + 1)), "The script in this project is larger than 1 MiB, so it cannot be opened here.", None, id="too-large"),
        pytest.param(lambda p: (p / "script.md").write_bytes(b"\xff\xfe bad"), "The script in this project is not valid UTF-8 text, so it cannot be opened here.", sha(b"\xff\xfe bad"), id="not-utf8"),
    ],
)
def test_a_script_that_cannot_be_read_is_a_problem_and_runs_no_plan(detail, project, make, message, revision):
    (project / "real.md").write_bytes(b"x")
    make(project)
    run = passing(BODIES)
    response, body = detail(run)
    assert response.status == 200 and run.calls == []
    assert body["script"]["problem"] == {"line": None, "message": message}
    assert (body["script"]["present"], body["script"]["ok"]) == (True, False)
    assert body["script"]["revision"] == revision


def voiced_project(project, eleven=False):
    (project / "script.md").write_bytes(SCRIPT)
    put_wavs(project, WAVS)
    put_record(project, BODIES, WAVS, eleven=eleven)


def test_a_voiced_gemini_project_reports_each_scene_and_the_common_settings(detail, project):
    voiced_project(project)
    _, body = detail()
    assert body["audio"] == {
        "scenes": [
            {"ordinal": 1, "voiced": True, "sha256": sha(WAVS[1]), "duration_ms": None, "recorded": True, "wav_matches_record": True, "text_matches": None,
             "voiced_text": BODIES[0]},  # no witness yet (line_timings.json comes at Pack): the plan body, not an error
            {"ordinal": 2, "voiced": True, "sha256": sha(WAVS[2]), "duration_ms": None, "recorded": True, "wav_matches_record": True, "text_matches": None,
             "voiced_text": BODIES[1]},
        ],
        "extra_ordinals": [], "record": "ok",
        "settings": {"voice": "alloy", "model": "local-http", "instruction": None},
    }
    (project / "audio" / "002.wav").unlink()
    assert [s["voiced_text"] for s in detail()[1]["audio"]["scenes"]] == [BODIES[0], None]  # unvoiced: no text


def test_text_matches_follows_the_record_alignment_and_is_false_for_an_edited_script(detail, project):
    voiced_project(project, eleven=True)
    assert [s["text_matches"] for s in detail()[1]["audio"]["scenes"]] == [True, True]
    _, edited = detail(passing(["Caf\xe9 one.", "Changed words."]))
    assert [(s["text_matches"], s["voiced_text"]) for s in edited["audio"]["scenes"]] == [(True, BODIES[0]), (False, BODIES[1])]
    assert edited["can"]["synth"]["rest"] is False  # the false witness refuses voicing the rest


def test_a_fresh_line_timings_entry_is_the_witness_for_a_gemini_scene(detail, project):
    voiced_project(project)
    write_timings(project, [(1, sha(WAVS[1]), [0]), (2, sha(WAVS[2]), [0])])
    (project / "line_timings.json").write_text(json.dumps({"scenes": [
        {"ordinal": 1, "sha256": sha(WAVS[1]), "lines": [{"text": "Caf\xe9 one.", "start_ms": 0}]},
        {"ordinal": 2, "sha256": sha(b"other"), "lines": [{"text": "Two", "start_ms": 0}]},
    ]}))
    scenes = detail()[1]["audio"]["scenes"]
    assert [s["text_matches"] for s in scenes] == [True, None]  # scene 2's entry is stale: no witness
    assert [s["voiced_text"] for s in scenes] == ["Caf\xe9 one.", BODIES[1]]  # the stale entry's "Two" is not shown


def test_a_wav_that_differs_from_the_record_is_flagged_and_an_unreadable_record_is_reported(detail, project):
    voiced_project(project)
    (project / "audio" / "002.wav").write_bytes(b"changed")
    scenes = detail()[1]["audio"]["scenes"]
    assert [s["wav_matches_record"] for s in scenes] == [True, False]
    (project / "synth_record.json").write_text("{")
    audio = detail()[1]["audio"]
    assert (audio["record"], audio["settings"]) == ("unreadable", None)
    assert [s["recorded"] for s in audio["scenes"]] == [False, False]


def test_mixed_recorded_settings_give_no_common_settings(detail, project):
    voiced_project(project)
    record = json.loads((project / "synth_record.json").read_text())
    record["scenes"][1]["voice"] = "Zephyr"
    (project / "synth_record.json").write_text(json.dumps(record))
    audio = detail()[1]["audio"]
    assert audio["record"] == "ok" and audio["settings"] is None


def test_the_key_file_is_never_read_as_the_record(detail, project):
    voiced_project(project)
    assert detail(key_file=project / "synth_record.json")[1]["audio"]["record"] == "unreadable"


def test_line_markers_report_state_stale_scenes_and_the_listen_estimate(detail, project):
    voiced_project(project)
    assert detail()[1]["line_markers"] == {
        "state": "none", "stale_scenes": [], "listen_scenes": 2, "audio_seconds": None, "hosted_price_usd_per_second": 0.00000333,
    }
    write_timings(project, [(1, sha(WAVS[1]), [0]), (2, sha(WAVS[2]), [0])])
    assert detail()[1]["line_markers"] == {
        "state": "fresh", "stale_scenes": [], "listen_scenes": 2, "audio_seconds": None, "hosted_price_usd_per_second": 0.00000333,
    }
    write_timings(project, [(1, sha(WAVS[1]), [0]), (2, "9" * 64, [0])])
    assert detail()[1]["line_markers"]["stale_scenes"] == [2]
    (project / "line_timings.json").write_text("{")
    assert detail()[1]["line_markers"]["state"] == "unreadable"


def test_beats_state_follows_the_script_revision(detail, project):
    (project / "script.md").write_bytes(SCRIPT)
    sidecar = {"version": 1, "script_sha256": sha(SCRIPT), "scenes": []}
    (project / "beats.json").write_text(json.dumps(sidecar))
    assert detail()[1]["beats"] == {"state": "fresh"}
    (project / "script.md").write_bytes(SCRIPT + b"\n")
    assert detail()[1]["beats"] == {"state": "stale"}
    (project / "beats.json").write_text("[]")
    assert detail()[1]["beats"] == {"state": "invalid"}


def test_the_pack_reports_the_manifest_and_the_timeline_separately(detail, project):
    (project / "scene_manifest.csv").write_text("x")
    assert detail()[1]["pack"] == {"manifest": True, "timeline": False}
    (project / "resolve_timeline.otio").write_text("{}")
    assert detail()[1]["pack"] == {"manifest": True, "timeline": True}


def test_kept_backups_is_true_for_an_exact_backup_file_and_null_while_a_job_holds_the_slot(detail, project):
    assert detail()[1]["kept_backups"] is False
    (project / "audio").mkdir()
    (project / "audio" / ".write-restart-0a1b-001.wav.tmp").write_bytes(b"x")
    assert detail()[1]["kept_backups"] is True
    assert detail(job_active=True)[1]["kept_backups"] is None


def test_can_flags_are_the_availability_table_over_what_was_read(detail, project):
    voiced_project(project)
    assert detail()[1]["can"] == {
        "synth": {"all": False, "rest": False, "restart": True},
        "synth_scene": True, "align": True, "beats": True, "beats_redo": False, "pack": True,
    }


def test_names_outside_the_fixed_list_are_never_read(detail, project, monkeypatch):
    voiced_project(project)
    (project / ".write-restart-0a1b-synth_record.json.tmp").write_text("garbage")
    (project / ".write-beats-0a1b.tmp").write_text("garbage")
    (project / "notes.txt").write_text("garbage")
    seen = []
    if sys.platform == "win32":
        win_open_mod = sys.modules["scenevoice.runtime._win_open"]
        real_win_open = win_open_mod.win_open_readonly

        def spy_win_open(path):
            seen.append(os.path.basename(path))
            return real_win_open(path)

        monkeypatch.setattr(win_open_mod, "win_open_readonly", spy_win_open)
        for mod_name in ("scenevoice.web.open_regular_file", "scenevoice.web.read_regular_bytes"):
            if mod_name in sys.modules:
                monkeypatch.setattr(sys.modules[mod_name], "win_open_readonly", spy_win_open)
    else:
        target = sys.modules["scenevoice.web.read_regular_bytes"].os  # the one `os` every no-follow open goes through
        real = target.open
        monkeypatch.setattr(target, "open", lambda path, *a, **k: seen.append(os.path.basename(path)) or real(path, *a, **k))
    detail()
    seen = [name for name in seen if not name.startswith("plan-")]  # the server's own temp file for the plan
    assert seen and set(seen) <= {"script.md", "synth_record.json", "line_timings.json", "beats.json", "001.wav", "002.wav"}


def test_p1_project_detail_attaches_scene_markup_summary_and_preserves_body_characters(detail, project):
    # P1: GET /api/projects/{id} attaches markup {tags, pause_requests} per scene (with safe fallback on unparseable body)
    # while keeping characters == len(scene.body) and total_characters unchanged for the J1 confirmation echo.
    bodies = [
        "Hello {{sigh}} {{pause:600ms}} {{whisper}}world{{/whisper}}.",
        "Broken {{unclosed tag",
    ]
    (project / "script.md").write_bytes(SCRIPT)
    _, body = detail(passing(bodies))
    scenes = body["script"]["scenes"]
    assert [s.get("markup") for s in scenes] == [
        {"tags": ["sigh", "whisper"], "pause_requests": 2},
        {"tags": [], "pause_requests": 1},
    ]
    assert [s["characters"] for s in scenes] == [len(bodies[0]), len(bodies[1])]
    assert body["script"]["total_characters"] == len(bodies[0]) + len(bodies[1])
