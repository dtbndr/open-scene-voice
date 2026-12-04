from collections.abc import Mapping
from dataclasses import dataclass

from scenevoice.pack.clip_frames import clip_frames
from scenevoice.pack.line_timing import LineTiming
from scenevoice.pack.timeline_constants import FRAME_RATE, PAUSE_FRAMES
from scenevoice.synth import PlanScene

Clip = tuple[int, int, int, list[LineTiming]]
Placed = tuple[int, int, int]


def place_markers(clips: list[Clip]) -> tuple[list[Placed], list[tuple[int, int]]]:
    """Place scene and line markers; clips are (ordinal, start frame, frames, lines).

    Returns (frame, ordinal, number) for each placed marker in ascending frame order (number 0 is the
    scene marker) and the skipped (ordinal, number) pairs in plan then line order.
    """
    placed: list[Placed] = []
    skipped: list[tuple[int, int]] = []
    for ordinal, start, frames, lines in clips:
        last = start + frames - 1
        wanted: list[tuple[int, int, int]] = [(start, 0, 0)]
        for number, line in enumerate(lines, 1):
            if line.start_ms is not None:
                frame = start + (line.start_ms * FRAME_RATE + 500) // 1000
                wanted.append((min(frame, last), 1, number))
        if frames <= 0:
            # A clip shorter than one frame holds no marker; clamping to last would land before the clip.
            skipped.extend((ordinal, number) for _, _, number in sorted(wanted, key=lambda w: w[2]))
            continue
        taken: set[int] = set()
        missed: list[int] = []
        for frame, _, number in sorted(wanted):
            while frame in taken and frame <= last:
                frame += 1
            if frame > last:
                missed.append(number)
                continue
            taken.add(frame)
            placed.append((frame, ordinal, number))
        skipped.extend((ordinal, number) for number in sorted(missed))
    placed.sort()
    return placed, skipped


@dataclass(frozen=True)
class MarkerLayout:
    """Clip start frames in plan order, the placed markers and the skipped (ordinal, number) pairs."""

    starts: list[int]
    placed: list[Placed]
    skipped: list[tuple[int, int]]


def layout_markers(
    scenes: list[PlanScene],
    frames: list[int],
    timings: Mapping[int, list[LineTiming]] | None = None,
) -> MarkerLayout:
    """Lay the clips out in plan order (whole timeline frames, PAUSE_FRAMES between clips) and place their markers.

    The one placement rule for both the timeline and the manifest. timings holds fresh lines only.
    """
    clips: list[Clip] = []
    starts: list[int] = []
    start = 0
    for index, (scene, wav_frames) in enumerate(zip(scenes, frames, strict=True)):
        if index > 0:
            start += PAUSE_FRAMES
        lines = [] if timings is None else timings.get(scene.ordinal, [])
        starts.append(start)
        clips.append((scene.ordinal, start, clip_frames(wav_frames), lines))
        start += clip_frames(wav_frames)
    placed, skipped = place_markers(clips)
    return MarkerLayout(starts, placed, skipped)
