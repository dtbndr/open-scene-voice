"""scene_manifest.csv marker rows (WS57 A1, shape A): one row per marker, from the same placement as the OTIO.

Rows, per scene in plan order: the scene row, then its placed line markers in frame order. offset_s is the
marker's place in its clip, timeline_s its place on the pack layout (clips in plan order, whole 1/24 s
frames, 10-frame gaps); both are seconds with 3 decimals. Skipped and null-start lines get no row.
"""

import csv
import io
import json

import pytest
from line_markers_helper import sha, write_timings
from pack_run_helper import make_out, put_wav, run_text, scene, write_plan

from scenevoice.pack import LineTiming, build_manifest, build_timeline, format_duration
from scenevoice.synth import PlanScene

HEADER = "scene,marker,line,label,file,duration_s,offset_s,timeline_s,text\n"
CAFE_1 = '1,scene,,"Café, au lait",audio/001.wav,2.100,0.000,0.000,First sentence.\n'
CAFE_2 = '2,scene,,"The ""big"" day",audio/002.wav,5.144,0.000,2.500,Second sentence.\n'
CAFE_1_LINES = (
    "1,line,1,,audio/001.wav,,0.042,0.042,First sentence.\n"
    "1,line,2,,audio/001.wav,,1.000,1.000,Second sentence.\n"
    "1,line,3,,audio/001.wav,,2.042,2.042,Third sentence.\n"
)
CAFE_2_LINES = "2,line,1,,audio/002.wav,,2.500,5.000,Fourth sentence.\n"
FRAMES = [50400, 123456]


def _cafe_scenes():
    return [
        PlanScene(1, "Café, au lait", "First sentence."),
        PlanScene(2, 'The "big" day', "Second sentence."),
    ]


def _cafe_timings():
    return {
        1: [
            LineTiming("First sentence.", 0),
            LineTiming("Second sentence.", 1000),
            LineTiming("Third sentence.", 2120),
        ],
        2: [LineTiming("Fourth sentence.", 2500)],
    }


@pytest.mark.parametrize(
    ("timings", "rows"),
    [
        (None, CAFE_1 + CAFE_2),
        (_cafe_timings(), CAFE_1 + CAFE_1_LINES + CAFE_2 + CAFE_2_LINES),
        ({2: _cafe_timings()[2]}, CAFE_1 + CAFE_2 + CAFE_2_LINES),
    ],
    ids=["no-timings", "fresh", "scene-1-stale-or-missing"],
)
def test_one_row_per_marker_scene_rows_always_line_rows_from_fresh_timings_only(timings, rows):
    # P1: wrong line times or text under a stale scene; freshness is decided upstream (fresh_timings),
    # so a scene absent from the fresh mapping keeps its scene row and gets no line rows.
    assert build_manifest(_cafe_scenes(), FRAMES, timings) == (HEADER + rows).encode("utf-8")


def test_clip_under_one_frame_keeps_its_scene_row_with_empty_times_and_no_line_rows():
    # P1: the 0-frame clip (no-editor path, WAV under 1000 frames) places no marker, so its scene row
    # keeps file and duration but leaves offset_s and timeline_s empty; the next clip starts after the gap.
    scenes = [PlanScene(1, "A", "a"), PlanScene(2, "B", "b")]
    timings = {1: [LineTiming("Hi.", 0)], 2: [LineTiming("Yo.", 500)]}
    expected = (
        HEADER
        + "1,scene,,A,audio/001.wav,0.042,,,a\n"
        + "2,scene,,B,audio/002.wav,1.000,0.000,0.417,b\n"
        + "2,line,1,,audio/002.wav,,0.500,0.917,Yo.\n"
    )
    assert build_manifest(scenes, [999, 24000], timings) == expected.encode("utf-8")


@pytest.mark.parametrize(
    "timings",
    [None, _cafe_timings(), {2: _cafe_timings()[2]}],
    ids=["absent", "fresh", "partly-stale"],
)
def test_manifest_marker_times_and_text_equal_the_timeline_markers(timings):
    # P1: one placement rule feeds both files; the CSV must never disagree with the OTIO.
    manifest = build_manifest(_cafe_scenes(), FRAMES, timings).decode("utf-8")
    rows = list(csv.DictReader(io.StringIO(manifest)))
    otio = json.loads(build_timeline(_cafe_scenes(), FRAMES, timings)[0])
    marks = otio["tracks"]["markers"]
    assert len(marks) >= 2, "positive control: both scene markers present"
    expected = [
        (format_duration(m["marked_range"]["start_time"]["value"] * 1000), m["comment"]) for m in marks
    ]
    assert [(r["timeline_s"], r["text"]) for r in rows] == expected


# run_pack wiring: the no-editor path reads line_timings.json and prints the editor path's NOTE lines.


def test_plain_run_writes_line_rows_from_fresh_timings(tmp_path):
    # P1: the no-editor path reads fresh line_timings.json, so non-Resolve users get line times.
    out = make_out(tmp_path, frames=(24000,))
    write_timings(out, [(1, sha(out, 1), [500])])
    code, text = run_text(write_plan(tmp_path, [scene(1, "One")]), out)
    assert code == 0
    assert text == f"scenevoice pack: OK 1 scenes written to {out / 'scene_manifest.csv'}\n"
    assert (out / "scene_manifest.csv").read_text().splitlines()[1:] == [
        "1,scene,,One,audio/001.wav,1.000,0.000,0.000,Hello.",
        "1,line,1,,audio/001.wav,,0.500,0.500,S1 line 1.",
    ]
    assert not (out / "resolve_timeline.otio").exists()


def test_plain_run_with_an_unusable_timings_file_notes_it_and_writes_scene_rows(tmp_path):
    # P1: the no-editor path never fails on a bad line_timings.json (check 4a is a NOTE on every run).
    out = make_out(tmp_path)
    (out / "line_timings.json").write_text("{not json")
    code, text = run_text(write_plan(tmp_path), out)
    lines = text.splitlines()
    assert code == 0
    assert len(lines) == 2
    assert lines[0].startswith("scenevoice pack: NOTE ") and "line_timings.json" in lines[0]
    assert lines[1] == f"scenevoice pack: OK 2 scenes written to {out / 'scene_manifest.csv'}"
    assert [row.split(",")[1] for row in (out / "scene_manifest.csv").read_text().splitlines()[1:]] == [
        "scene",
        "scene",
    ]


def test_plain_run_prints_the_ordered_notes_for_a_short_clip_without_an_entry(tmp_path):
    # P1: the no-editor path says why a scene has no marker times (missing entry, then the scene skip).
    out = tmp_path / "out"
    out.mkdir()
    put_wav(out, 1, 999)
    put_wav(out, 2, 24000)
    write_timings(out, [(2, sha(out, 2), [0])])
    code, text = run_text(write_plan(tmp_path), out)
    assert code == 0
    assert text == (
        "scenevoice pack: NOTE scene 1: no line timings entry, scene marker only\n"
        "scenevoice pack: NOTE scene 1: scene marker skipped, clip shorter than one frame\n"
        f"scenevoice pack: OK 2 scenes written to {out / 'scene_manifest.csv'}\n"
    )
    assert (out / "scene_manifest.csv").read_text().splitlines()[1] == "1,scene,,One,audio/001.wav,0.042,,,Hello."


def test_p1_build_manifest_strips_scene_body_markup_and_keeps_title_literal():
    # P1: scene_manifest.csv scene row text emits clean spoken text with markup stripped,
    # while scene label (title) stays literal and line rows come verbatim from line_timings.json.
    scenes = [
        PlanScene(
            1,
            "Opening {{literal}}",
            "{{sigh}} Hello. {{pause:800ms}} {{whisper}}Watch closely.{{/whisper}} Use \\{{braces\\}}.",
        )
    ]
    timings = {
        1: [
            LineTiming("Hello.", 720),
            LineTiming("Watch closely.", 2896),
            LineTiming("Use {{braces}}.", 4480),
        ]
    }
    manifest = build_manifest(scenes, [124800], timings).decode("utf-8")
    rows = list(csv.DictReader(io.StringIO(manifest)))
    assert rows[0]["marker"] == "scene"
    assert rows[0]["label"] == "Opening {{literal}}"
    assert rows[0]["text"] == "Hello. Watch closely. Use {{braces}}."
    assert [r["text"] for r in rows[1:]] == ["Hello.", "Watch closely.", "Use {{braces}}."]
