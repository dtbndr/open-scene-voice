"""Wiring of `align --aligner local`: routing, reporting, key isolation, one setup."""

import hashlib
import json
import sys

import pytest
from align_run_helper import BODIES, KEY, NoTerminal, pack_dir, record_entries
from record_helper import eleven_entry, local_http_entry, write_record

from scenevoice.align import split_sentences
from scenevoice.align.local_aligner import AlignerUnavailable
from scenevoice.align.scene_timings import SceneTimings
from scenevoice.cli.main import main
from scenevoice.pack import (
    SAMPLE_FRAMES_PER_TIMELINE_FRAME,
    LineTiming,
    check_line_timings,
    check_pack_plan,
)
from scenevoice.progress import Failure
from scenevoice.synth import load_scene_wavs
from scenevoice.tools.settings import LOCAL_HTTP_ASR_URL

PREFIX = "scenevoice align: "


@pytest.fixture(autouse=True)
def clean_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(sys, "stdin", NoTerminal())


class LocalFake:
    """The injected local aligner: one start per sentence, remembers which scenes it saw."""

    def __init__(self, fail_scene=None, fail=None):
        self.seen = []
        self.fail_scene = fail_scene
        self.fail = fail

    def __call__(self, scene, wav):
        self.seen.append(scene.ordinal)
        if scene.ordinal == self.fail_scene:
            return self.fail
        lines = [
            LineTiming(t, 100 * i) for i, t in enumerate(split_sentences(scene.body))
        ]
        return SceneTimings(scene.ordinal, hashlib.sha256(wav.data).hexdigest(), lines)


def poisoned_transcriber(key):
    raise AssertionError("local_align: the OpenRouter factory must not be touched")


def run(plan, out, local, *extra, factory=None):
    built = []

    def local_factory(environ, directory):
        assert directory == str(out)  # DIR is an explicit parameter
        built.append(environ)
        if factory is not None:
            return factory(environ)
        return local

    code = main(
        ["align", "--aligner", "local", *extra, str(plan), str(out)],
        transcriber_factory=poisoned_transcriber,
        local_aligner_factory=local_factory,
    )
    return code, built


def test_local_align_reports_aligned_locally_and_passes_check_4a(tmp_path, capsys):
    # rule: local scenes are never reported "transcribed"; output satisfies check 4a
    plan, out, _ = pack_dir(tmp_path, BODIES)
    local = LocalFake()
    code, built = run(plan, out, local)
    err = capsys.readouterr().err.splitlines()
    assert code == 0 and len(built) == 1 and local.seen == [1, 2]
    assert err[0] == PREFIX + "NOTE no synth_record.json, all scenes aligned locally"
    assert (
        err[-1]
        == PREFIX
        + "OK 2 scenes, 4 lines, 0 unmatched, 0 from synth record, 2 aligned locally"
    )
    assert "transcribed" not in "\n".join(err)
    scenes = check_pack_plan(plan, None)
    wavs = load_scene_wavs(scenes, out, SAMPLE_FRAMES_PER_TIMELINE_FRAME)
    checked = check_line_timings(out, scenes, wavs)
    assert not isinstance(checked, str)
    freshness, absent = checked
    assert not absent and sorted(freshness.fresh) == [1, 2] and freshness.unusable == []


def test_local_align_mismatched_scene_only_goes_local(tmp_path, capsys):
    # rule: check 5a always wins; outcome (f) scene alone takes the local aligner
    plan, out, wavs = pack_dir(tmp_path, BODIES)
    entries = record_entries(wavs, BODIES, [{0: 0.2}, {0: 0.1}])
    entries[1] = eleven_entry(2, wavs[1], "other text")
    write_record(out, *entries)
    local = LocalFake()
    code, _ = run(plan, out, local)
    err = capsys.readouterr().err.splitlines()
    assert code == 0 and local.seen == [2]
    assert (
        PREFIX + "NOTE scene 2: alignment text differs from plan body, aligned locally"
        in err
    )
    assert err[-1].endswith("1 from synth record, 1 aligned locally")


def test_local_align_all_record_pack_never_builds_local_state(tmp_path, capsys):
    # rule: a missing extra or model never matters when no scene routes local
    plan, out, wavs = pack_dir(tmp_path, BODIES)
    write_record(out, *record_entries(wavs, BODIES, [{0: 0.2}, {0: 0.1}]))

    def boom(environ):
        raise AssertionError("local state must not be built")

    code, built = run(plan, out, None, factory=boom)
    assert code == 0 and built == []
    assert (
        capsys.readouterr()
        .err.splitlines()[-1]
        .endswith("2 from synth record, 0 aligned locally")
    )


def test_local_align_never_touches_keys(tmp_path, monkeypatch, capsys):
    # security criterion: key leak; the local path never reads keys, .env or the key file, and builds no
    # OpenRouter client (kills align/run_align_local_path_reads_keys by running past line 126 through line 127)
    plan, out, _ = pack_dir(tmp_path, BODIES[:1])
    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=from-dotenv\n")
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)

    def no_resolve(*a, **k):
        raise AssertionError("local_align: resolve_env must not be called")

    monkeypatch.setattr(
        sys.modules["scenevoice.align.run_align"], "resolve_env", no_resolve
    )
    local = LocalFake()
    code = main(
        ["align", "--aligner", "local", str(plan), str(out)],
        transcriber_factory=poisoned_transcriber,
        local_aligner_factory=lambda environ, directory: local,
    )
    captured = capsys.readouterr()
    assert code == 0 and captured.out == "" and KEY not in captured.err and "from-dotenv" not in captured.err
    assert local.seen == [1]  # positive control: the injected local aligner ran
    written = json.loads((out / "line_timings.json").read_text())
    assert written["scenes"][0]["lines"][0]["start_ms"] == 0


def test_default_local_align_fails_with_unconfigured_asr_hint_without_reading_keys(tmp_path, monkeypatch, capsys):
    # security criterion: key leak + paid call without confirm; --aligner local-http fails with
    # actionable local-http ASR setup hint without reading keys, .env, or calling OpenRouter;
    # --aligner local fails with scenevoice-local setup hint without reading keys or calling OpenRouter.
    plan, out, _ = pack_dir(tmp_path, BODIES[:1])
    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=from-dotenv\n")
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))

    def no_resolve(*a, **k):
        raise AssertionError("local_align: resolve_env must not be called")

    monkeypatch.setattr(sys.modules["scenevoice.align.run_align"], "resolve_env", no_resolve)
    code_http = main(["align", "--aligner", "local-http", str(plan), str(out)], transcriber_factory=poisoned_transcriber)
    captured_http = capsys.readouterr()
    assert code_http == 1 and captured_http.out == ""
    assert LOCAL_HTTP_ASR_URL in captured_http.err and "scenevoice tools set" in captured_http.err
    assert len(captured_http.err.splitlines()) == 1
    assert KEY not in captured_http.err and "from-dotenv" not in captured_http.err
    assert not (out / "line_timings.json").exists()

    code_local = main(["align", "--aligner", "local", str(plan), str(out)], transcriber_factory=poisoned_transcriber)
    captured_local = capsys.readouterr()
    assert code_local == 1 and captured_local.out == ""
    assert "scenevoice-local" in captured_local.err
    assert len(captured_local.err.splitlines()) == 1
    assert KEY not in captured_local.err and "from-dotenv" not in captured_local.err
    assert not (out / "line_timings.json").exists()


def test_unflagged_local_pack_align_fails_with_unconfigured_asr_hint_paid_call_without_confirm(
    tmp_path, monkeypatch, capsys
):
    # security criterion: paid call without confirm; a local-voice pack with no flag fails plainly with
    # actionable local-http ASR setup hint and never falls back to OpenRouter, even with a key at hand.
    plan, out, wavs = pack_dir(tmp_path, BODIES)
    write_record(out, *[local_http_entry(n, w) for n, w in enumerate(wavs, 1)])
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)

    def no_resolve(*a, **k):
        raise AssertionError("local_align: resolve_env must not be called")

    monkeypatch.setattr(sys.modules["scenevoice.align.run_align"], "resolve_env", no_resolve)
    code = main(["align", str(plan), str(out)], transcriber_factory=poisoned_transcriber)
    err = capsys.readouterr().err
    assert code == 1 and LOCAL_HTTP_ASR_URL in err and "scenevoice tools set" in err
    assert len(err.splitlines()) == 1
    assert not (out / "line_timings.json").exists()


def test_local_align_setup_failure_is_plain_without_scene_prefix(tmp_path, capsys):
    # rule: setup failures are kind other, no scene prefix, no traceback, no scene work
    plan, out, _ = pack_dir(tmp_path, BODIES)

    def unavailable(environ):
        raise AlignerUnavailable("local aligner setup failed")

    code, _ = run(plan, out, None, "--progress", "json", factory=unavailable)
    lines = capsys.readouterr().err.splitlines()
    assert code == 1 and len(lines) == 1 and "Traceback" not in lines[0]
    event = json.loads(lines[0])
    assert event["kind"] == "other" and event["scene"] is None
    assert event["message"] == "local aligner setup failed"
    assert not (out / "line_timings.json").exists()


def test_local_align_scene_failure_carries_scene_prefix_and_progress(tmp_path, capsys):
    # rule: failures inside the scene loop get "scene N: " and scene=n; started line says locally
    plan, out, _ = pack_dir(tmp_path, BODIES)
    local = LocalFake(
        fail_scene=2,
        fail=Failure("the audio is too short to align this text", kind="other"),
    )
    code, _ = run(plan, out, local, "--progress", "json")
    events = [json.loads(x) for x in capsys.readouterr().err.splitlines()]
    texts = [e.get("message") or e.get("text") for e in events]
    assert code == 1
    assert "scene 1/2 aligning locally" in texts and "scene 1/2 aligned" in texts
    fail = events[-1]
    assert fail["scene"] == 2 and fail["kind"] == "other"
    assert fail["message"] == "scene 2: the audio is too short to align this text"
