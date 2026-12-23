from collections.abc import Mapping

from scenevoice.markup import strip_markup
from scenevoice.pack.format_duration import format_duration
from scenevoice.pack.line_timing import LineTiming
from scenevoice.pack.place_markers import layout_markers
from scenevoice.pack.timeline_constants import SAMPLE_FRAMES_PER_TIMELINE_FRAME
from scenevoice.synth import PlanScene, audio_rel_path

_HEADER = "scene,marker,line,label,file,duration_s,offset_s,timeline_s,text\n"


def _field(text: str) -> str:
    if any(c in text for c in ',"\n\r'):
        return '"' + text.replace('"', '""') + '"'
    return text


def _seconds(timeline_frames: int) -> str:
    """Timeline frames (1/24 s) as seconds with 3 decimals, by the duration rule."""
    return format_duration(timeline_frames * SAMPLE_FRAMES_PER_TIMELINE_FRAME)


def build_manifest(
    scenes: list[PlanScene],
    frames: list[int],
    timings: Mapping[int, list[LineTiming]] | None = None,
) -> bytes:
    """One row per marker: per scene in plan order its scene row, then its placed line markers in frame order.

    Placement is layout_markers, as for the timeline; timings holds fresh lines only. A scene row whose marker
    was skipped (clip under one frame) leaves offset_s and timeline_s empty; skipped lines get no row.
    """
    layout = layout_markers(scenes, frames, timings)
    placed: dict[int, list[tuple[int, int]]] = {}
    for frame, ordinal, number in layout.placed:
        placed.setdefault(ordinal, []).append((frame, number))
    rows = [_HEADER]
    for scene, count, start in zip(scenes, frames, layout.starts, strict=True):
        file = audio_rel_path(scene.ordinal)
        mine = placed.get(scene.ordinal, [])
        times = ["", ""]
        if mine and mine[0][1] == 0:
            times = [_seconds(mine[0][0] - start), _seconds(mine[0][0])]
        scene_text = strip_markup(scene.body) if scene.body.strip() else scene.body
        fields = [str(scene.ordinal), "scene", "", scene.title, file, format_duration(count), *times, scene_text]
        rows.append(",".join(_field(f) for f in fields) + "\n")
        lines = (timings or {}).get(scene.ordinal, [])
        for frame, number in mine:
            if number == 0:
                continue
            fields = [
                str(scene.ordinal), "line", str(number), "", file, "",
                _seconds(frame - start), _seconds(frame), lines[number - 1].text,
            ]
            rows.append(",".join(_field(f) for f in fields) + "\n")
    return "".join(rows).encode("utf-8")
