"""run_preflight portable markup validation, compilation, buffered NOTE warnings, and --strict-markup."""

import sys
from dataclasses import replace

import pytest
from preflight_helper import preflight, spy_calls

from scenevoice.markup import PauseSegment, SpokenSegment
from scenevoice.progress import Failure
from scenevoice.synth import PlanScene, PreflightResult, RecordSettings
from scenevoice.synth.provider_registry import (
    DEEPGRAM,
    ELEVENLABS,
    LOCAL_STARTER,
    OPENROUTER,
)
from scenevoice.validation import Violation

FLASH = "eleven_flash_v2_5"
V4 = "eleven_v4"
DEEPGRAM_AURA2 = "deepgram-aura-2"
LOCAL_KOKORO = "local-kokoro"
OPENROUTER_UNMAPPED = "acme/voice-v1"
DEEPGRAM_ENV = {"DEEPGRAM_API_KEY": "dg-test-key"}
OPENROUTER_ENV = {"OPENROUTER_API_KEY": "or-test-key"}


def _spec_with_ready_spy():
    ready_calls: list[str] = []

    def check_ready(_env, model: str) -> str | None:
        ready_calls.append(model)
        return None

    return replace(ELEVENLABS, check_ready=check_ready), ready_calls


@pytest.mark.parametrize(
    "bad_body",
    [
        pytest.param("Hello {{bogus}} world", id="invalid-syntax"),
        pytest.param("{{pause}} {{sigh}}", id="zero-speakable"),
    ],
)
@pytest.mark.parametrize("scene", [None, 1], ids=["full-mode", "scene-mode-non-selected"])
def test_p0_invalid_or_zero_speakable_markup_fails_before_env_ready_and_out_dir(
    tmp_path, monkeypatch, bad_body, scene
):
    # P0: invalid markup or zero-speakable scene fails in run_preflight (invalid_input) across all scenes
    # before check_limits, resolve_env, check_ready, or out_dir creation.
    calls = spy_calls(monkeypatch, "check_limits", "resolve_env", "prepare_out_dir")
    spec, ready_calls = _spec_with_ready_spy()
    out = tmp_path / "out"
    result = preflight(
        tmp_path,
        out,
        n=2,
        bodies={1: "Good scene.", 2: bad_body},
        scene=scene,
        spec=spec,
        model=FLASH,
        check_ready=True,
    )
    assert isinstance(result, Failure)
    assert result.kind == "invalid_input"
    assert result.scene == 2
    assert "scene 2:" in result
    assert calls == []
    assert ready_calls == []
    assert not out.exists()


def test_p0_check_limits_enforces_compiled_body_size_custom_and_default_fallback(tmp_path):
    # P0: check_limits checks compiled bodies (not raw markup) for both custom body_check and body_check=None fallback.
    # "{{pause}}" (9 bytes raw) compiles to '<break time="0.5s" />' (21 bytes) for eleven_flash_v2_5.
    def max_15_chars(scenes):
        for s in scenes:
            if len(s.body) > 15:
                return Violation("synth-limit", f"scene {s.ordinal} exceeds 15 chars")
        return None

    res_custom = preflight(
        tmp_path,
        tmp_path / "out_custom",
        n=1,
        bodies={1: "Hi {{pause}}"},  # 12 chars raw, 24 chars compiled
        model=FLASH,
        body_check=max_15_chars,
    )
    assert isinstance(res_custom, str) and "exceeds 15 chars" in res_custom

    # body_check=None falls back to check_body_bytes (8000 UTF-8 bytes):
    # raw body = 7900 + 1 + 90 = 7991 bytes (<= 8000), compiled = 7900 + 1 + 210 = 8111 bytes (> 8000).
    raw_near_limit = "a" * 7900 + " " + "{{pause}}" * 10
    assert len(raw_near_limit.encode("utf-8")) <= 8000
    res_default = preflight(
        tmp_path,
        tmp_path / "out_default",
        n=1,
        bodies={1: raw_near_limit},
        model=FLASH,
        body_check=None,
    )
    assert isinstance(res_default, str) and not isinstance(res_default, PreflightResult)


def test_p0_default_mode_compiles_for_effective_model_and_strips_plan_for_neighbours(tmp_path):
    # P0: default mode compiles target scenes for effective_model (model -> settings.model -> spec.models[0])
    # and stores clean-stripped plain text in PreflightResult.plan for neighbour_texts.
    bodies = {
        1: "Hello {{pause:500ms}} {{sigh}} {{whisper}}secret{{/whisper}}.",
        2: "Next {{pause:long}} line.",
    }
    res_flash = preflight(tmp_path, tmp_path / "out_flash", n=2, bodies=bodies, model=FLASH)
    assert isinstance(res_flash, PreflightResult)
    assert res_flash.scenes == [
        PlanScene(1, "t", 'Hello <break time="0.5s" /> secret.'),
        PlanScene(2, "t", 'Next <break time="1s" /> line.'),
    ]
    assert res_flash.plan == (
        PlanScene(1, "t", "Hello secret."),
        PlanScene(2, "t", "Next line."),
    )

    # effective_model falls back to settings.model when model="" (eleven_v4 compiles {{sigh}} -> [sighs]).
    res_settings = preflight(
        tmp_path,
        tmp_path / "out_v4",
        n=1,
        bodies={1: "Oh {{sigh}} okay."},
        model="",
        settings=RecordSettings("voice-id", V4, None),
    )
    assert isinstance(res_settings, PreflightResult)
    assert res_settings.scenes == [PlanScene(1, "t", "Oh [sighs] okay.")]
    assert res_settings.plan == (PlanScene(1, "t", "Oh okay."),)


def test_p1_default_mode_buffers_markup_notes_until_preflight_succeeds(tmp_path):
    # P1: markup NOTE warnings are emitted only after all preflight checks succeed; failed runs emit zero markup NOTEs.
    bodies = {1: "Hello {{sigh}} {{whisper}}secret{{/whisper}}."}
    notes_ok: list[str] = []
    ok = preflight(tmp_path, tmp_path / "out_ok", n=1, bodies=bodies, model=FLASH, note=notes_ok.append)
    assert isinstance(ok, PreflightResult)
    assert len(notes_ok) == 1
    assert "scene 1" in notes_ok[0] and FLASH in notes_ok[0]
    assert "sigh" in notes_ok[0] and "whisper" in notes_ok[0]

    # Failed run (missing key): zero markup NOTEs emitted.
    notes_missing_key: list[str] = []
    fail_key = preflight(
        tmp_path, tmp_path / "out_missing", n=1, bodies=bodies, model=FLASH, env={}, note=notes_missing_key.append
    )
    assert isinstance(fail_key, Failure) and fail_key.kind == "missing_key"
    assert notes_missing_key == []

    # Failed run (collision): zero markup NOTEs emitted.
    out_collide = tmp_path / "out_collide"
    (out_collide / "audio").mkdir(parents=True)
    (out_collide / "audio" / "001.wav").write_bytes(b"old")
    notes_collide: list[str] = []
    fail_collide = preflight(
        tmp_path, out_collide, n=1, bodies=bodies, model=FLASH, note=notes_collide.append
    )
    assert isinstance(fail_collide, str) and "output already exists" in fail_collide
    assert notes_collide == []


def test_p0_strict_markup_fails_closed_before_env_ready_and_out_dir(tmp_path, monkeypatch):
    # P0: --strict-markup fails closed (invalid_input) before resolve_env, check_ready, and out_dir creation,
    # naming effective_model, affected scene ordinal(s), and unsupported tag(s).
    calls = spy_calls(monkeypatch, "resolve_env", "prepare_out_dir")
    spec, ready_calls = _spec_with_ready_spy()
    out = tmp_path / "out_strict"
    result = preflight(
        tmp_path,
        out,
        n=2,
        bodies={1: "Hello {{sigh}}.", 2: "{{whisper}}Quiet{{/whisper}}."},
        spec=spec,
        model=FLASH,
        check_ready=True,
        strict_markup=True,
    )
    assert isinstance(result, Failure)
    assert result.kind == "invalid_input"
    assert FLASH in result
    assert "scene 1" in result and "sigh" in result
    assert "scene 2" in result and "whisper" in result
    assert calls == []
    assert ready_calls == []
    assert not out.exists()


def test_p0_strict_markup_and_notes_in_scene_mode_apply_only_to_selected_scenes(tmp_path):
    # P0: in --scene mode, --strict-markup and markup NOTEs evaluate only selected scenes;
    # unsupported tags on non-selected scenes do not block selected scenes.
    out = tmp_path / "out"
    (out / "audio").mkdir(parents=True)
    bodies = {
        1: "Clean {{pause:500ms}} line.",
        2: "Unsupported {{sigh}} line.",
    }
    notes: list[str] = []
    ok = preflight(
        tmp_path,
        out,
        n=2,
        bodies=bodies,
        scene=1,
        model=FLASH,
        strict_markup=True,
        note=notes.append,
    )
    assert isinstance(ok, PreflightResult)
    assert ok.scenes == [PlanScene(1, "t", 'Clean <break time="0.5s" /> line.')]
    assert ok.plan == (
        PlanScene(1, "t", "Clean line."),
        PlanScene(2, "t", "Unsupported line."),
    )
    assert notes == []

    # Selecting scene 2 with strict_markup=True fails closed with scene=2.
    fail = preflight(
        tmp_path,
        out,
        n=2,
        bodies=bodies,
        scene=2,
        model=FLASH,
        strict_markup=True,
    )
    assert isinstance(fail, Failure)
    assert fail.kind == "invalid_input"
    assert fail.scene == 2
    assert FLASH in fail and "scene 2" in fail and "sigh" in fail


@pytest.mark.parametrize(
    ("spec", "model", "env"),
    [
        pytest.param(LOCAL_STARTER, LOCAL_KOKORO, {}, id="local-kokoro"),
        pytest.param(DEEPGRAM, DEEPGRAM_AURA2, DEEPGRAM_ENV, id="deepgram-aura-2"),
        pytest.param(OPENROUTER, OPENROUTER_UNMAPPED, OPENROUTER_ENV, id="openrouter-unmapped"),
    ],
)
def test_p0_non_native_model_accepts_pause_only_under_strict_markup_and_still_handles_other_tags(
    tmp_path, spec, model, env
):
    # P0: non-native pause models omit "pause" from unsupported_tags so pause-only scripts pass --strict-markup
    # with zero "pause" strip NOTEs, while unsupported cues/spans still strip with NOTEs and fail --strict-markup.
    notes_pause: list[str] = []
    ok = preflight(
        tmp_path,
        tmp_path / "out_pause",
        n=1,
        bodies={1: "Hello {{pause:500ms}} world."},
        spec=spec,
        model=model,
        env=env,
        check_ready=False,
        strict_markup=True,
        note=notes_pause.append,
    )
    assert isinstance(ok, PreflightResult)
    assert not any("does not support markup" in n for n in notes_pause)

    # Unsupported cue + span alongside pause still strip with NOTE in default mode (without naming pause).
    mixed_body = {1: "Hello {{pause:500ms}} {{sigh}} {{whisper}}secret{{/whisper}}."}
    notes_mixed: list[str] = []
    ok_mixed = preflight(
        tmp_path,
        tmp_path / "out_mixed",
        n=1,
        bodies=mixed_body,
        spec=spec,
        model=model,
        env=env,
        check_ready=False,
        strict_markup=False,
        note=notes_mixed.append,
    )
    assert isinstance(ok_mixed, PreflightResult)
    strip_notes = [n for n in notes_mixed if "does not support markup" in n]
    assert len(strip_notes) == 1
    assert "sigh" in strip_notes[0] and "whisper" in strip_notes[0]
    assert "pause" not in strip_notes[0]

    # Same mixed body fails closed under --strict-markup naming sigh and whisper (not pause).
    fail_strict = preflight(
        tmp_path,
        tmp_path / "out_strict_fail",
        n=1,
        bodies=mixed_body,
        spec=spec,
        model=model,
        env=env,
        check_ready=False,
        strict_markup=True,
    )
    assert isinstance(fail_strict, Failure)
    assert fail_strict.kind == "invalid_input"
    assert fail_strict.scene == 1
    assert "sigh" in fail_strict and "whisper" in fail_strict
    assert "pause" not in fail_strict


def test_p1_hosted_non_native_emits_buffered_strip_then_split_notes_in_ordinal_order(tmp_path):
    # P1: hosted non-native providers emit buffered NOTEs per target scene in ascending ordinal order:
    # strip NOTE (if any) immediately followed by hosted split-request NOTE (if spoken_segment_count > 1),
    # including punctuation-only tail splits, and emit zero NOTEs when preflight fails.
    bodies = {
        1: "Alpha {{sigh}} {{pause:500ms}} beta.",
        2: "Hello {{whisper}}world{{/whisper}}{{pause:500ms}}.",  # punctuation-only tail -> 2 spoken segments
    }
    notes: list[str] = []
    ok = preflight(
        tmp_path,
        tmp_path / "out_ok",
        n=2,
        bodies=bodies,
        spec=DEEPGRAM,
        model=DEEPGRAM_AURA2,
        env=DEEPGRAM_ENV,
        note=notes.append,
    )
    assert isinstance(ok, PreflightResult)
    assert notes == [
        f"scene 1: {DEEPGRAM_AURA2} does not support markup tag sigh; stripped",
        f"scene 1: pause synthesis splits into 2 hosted requests for {DEEPGRAM_AURA2}",
        f"scene 2: {DEEPGRAM_AURA2} does not support markup tag whisper; stripped",
        f"scene 2: pause synthesis splits into 2 hosted requests for {DEEPGRAM_AURA2}",
    ]

    # Failed preflight (missing key): zero strip or split NOTEs emitted.
    notes_fail: list[str] = []
    fail = preflight(
        tmp_path,
        tmp_path / "out_missing",
        n=2,
        bodies=bodies,
        spec=DEEPGRAM,
        model=DEEPGRAM_AURA2,
        env={},
        note=notes_fail.append,
    )
    assert isinstance(fail, Failure) and fail.kind == "missing_key"
    assert notes_fail == []


def test_p1_no_split_note_for_single_spoken_chunk_keyless_local_or_unselected_scene(tmp_path):
    # P1: no hosted split-request NOTE is emitted for leading/trailing-only pauses (1 spoken chunk),
    # keyless local providers (not spec.env_names), or non-selected scenes in --scene mode.
    # Positive control: 2-chunk hosted scene DOES emit the split NOTE.
    pos_notes: list[str] = []
    pos = preflight(
        tmp_path,
        tmp_path / "out_pos",
        n=1,
        bodies={1: "A {{pause:500ms}} B."},
        spec=DEEPGRAM,
        model=DEEPGRAM_AURA2,
        env=DEEPGRAM_ENV,
        note=pos_notes.append,
    )
    assert isinstance(pos, PreflightResult)
    assert pos_notes == [f"scene 1: pause synthesis splits into 2 hosted requests for {DEEPGRAM_AURA2}"]

    # Leading/trailing-only pause (1 spoken segment) on hosted provider -> no split NOTE.
    edge_notes: list[str] = []
    edge = preflight(
        tmp_path,
        tmp_path / "out_edge",
        n=1,
        bodies={1: "{{pause:500ms}} Hello {{pause:500ms}}"},
        spec=DEEPGRAM,
        model=DEEPGRAM_AURA2,
        env=DEEPGRAM_ENV,
        note=edge_notes.append,
    )
    assert isinstance(edge, PreflightResult)
    assert edge_notes == []

    # Keyless local provider with 2 spoken segments -> no split NOTE.
    local_notes: list[str] = []
    local_ok = preflight(
        tmp_path,
        tmp_path / "out_local",
        n=1,
        bodies={1: "A {{pause:500ms}} B."},
        spec=LOCAL_STARTER,
        model=LOCAL_KOKORO,
        env={},
        check_ready=False,
        note=local_notes.append,
    )
    assert isinstance(local_ok, PreflightResult)
    assert local_notes == []

    # --scene 1 mode on hosted provider: scene 2 pause does not emit a split NOTE.
    out_scene = tmp_path / "out_scene"
    (out_scene / "audio").mkdir(parents=True)
    scene_notes: list[str] = []
    scene_ok = preflight(
        tmp_path,
        out_scene,
        n=2,
        bodies={1: "Plain scene.", 2: "Alpha {{pause:500ms}} beta."},
        scene=1,
        spec=DEEPGRAM,
        model=DEEPGRAM_AURA2,
        env=DEEPGRAM_ENV,
        note=scene_notes.append,
    )
    assert isinstance(scene_ok, PreflightResult)
    assert scene_notes == []


def test_p0_preflight_result_scenes_plan_and_scene_segments_contract(tmp_path):
    # P0: PreflightResult.scenes stores compiled.segments[0].text for native-pause models and
    # strip_nodes(parsed) for pause-stitched models; PreflightResult.plan stores strip_nodes(parsed);
    # PreflightResult.scene_segments maps target scene ordinals to compiled.segments.
    bodies = {1: "Hello {{pause:500ms}} world.", 2: "Second {{pause:1s}} line."}

    native = preflight(
        tmp_path, tmp_path / "out_native", n=2, bodies=bodies, spec=ELEVENLABS, model=FLASH
    )
    assert isinstance(native, PreflightResult)
    assert native.scenes == [
        PlanScene(1, "t", 'Hello <break time="0.5s" /> world.'),
        PlanScene(2, "t", 'Second <break time="1s" /> line.'),
    ]
    assert native.plan == (
        PlanScene(1, "t", "Hello world."),
        PlanScene(2, "t", "Second line."),
    )
    assert native.scene_segments == {
        1: (SpokenSegment('Hello <break time="0.5s" /> world.'),),
        2: (SpokenSegment('Second <break time="1s" /> line.'),),
    }

    stitched = preflight(
        tmp_path,
        tmp_path / "out_stitched",
        n=2,
        bodies=bodies,
        spec=LOCAL_STARTER,
        model=LOCAL_KOKORO,
        env={},
        check_ready=False,
    )
    assert isinstance(stitched, PreflightResult)
    assert stitched.scenes == [
        PlanScene(1, "t", "Hello world."),
        PlanScene(2, "t", "Second line."),
    ]
    assert stitched.plan == (
        PlanScene(1, "t", "Hello world."),
        PlanScene(2, "t", "Second line."),
    )
    assert stitched.scene_segments == {
        1: (SpokenSegment("Hello"), PauseSegment(500), SpokenSegment("world.")),
        2: (SpokenSegment("Second"), PauseSegment(1000), SpokenSegment("line.")),
    }

    # Scene mode maps only target scene ordinal(s) in scene_segments.
    out_scene = tmp_path / "out_scene"
    (out_scene / "audio").mkdir(parents=True)
    selected = preflight(
        tmp_path,
        out_scene,
        n=2,
        bodies=bodies,
        scene=2,
        spec=LOCAL_STARTER,
        model=LOCAL_KOKORO,
        env={},
        check_ready=False,
    )
    assert isinstance(selected, PreflightResult)
    assert list(selected.scene_segments) == [2]
    assert selected.scene_segments[2] == (SpokenSegment("Second"), PauseSegment(1000), SpokenSegment("line."))


@pytest.mark.parametrize("scene", [None, 1], ids=["full-mode", "scene-mode-non-selected"])
def test_p0_stitched_silence_budget_fails_closed_before_env_ready_and_out_dir(
    tmp_path, monkeypatch, scene
):
    # P0: check_stitched_silence_budget fails closed with Failure(..., "invalid_input", scene=ordinal)
    # across all scenes before resolve_env, check_ready, or out_dir creation/probes.
    monkeypatch.setattr(sys.modules["scenevoice.synth.pause_stitch"], "MAX_STITCHED_FRAMES", 24_000)
    calls = spy_calls(monkeypatch, "resolve_env", "prepare_out_dir")
    ready_calls: list[str] = []

    def check_ready(_env, model: str) -> str | None:
        ready_calls.append(model)
        return None

    spec = replace(DEEPGRAM, check_ready=check_ready)
    out = tmp_path / "out_budget"
    result = preflight(
        tmp_path,
        out,
        n=2,
        bodies={1: "Good scene.", 2: "Too long {{pause:1000ms}} pause."},
        scene=scene,
        spec=spec,
        model=DEEPGRAM_AURA2,
        env=DEEPGRAM_ENV,
        check_ready=True,
    )
    assert isinstance(result, Failure)
    assert result.kind == "invalid_input"
    assert result.scene == 2
    assert "scene 2:" in result
    assert calls == []
    assert ready_calls == []
    assert not out.exists()
