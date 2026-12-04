from scenevoice.align.record_routing import RecordRouting
from scenevoice.align.scene_timings import SceneTimings


def format_ok(
    scenes: list[SceneTimings], routing: RecordRouting, local: bool = False, local_voice_scenes: int = 0
) -> str:
    """The OK text (no prefix): scene, line and unmatched counts, then the two source counts.

    `local_voice_scenes` is how many local-provider scenes were aligned on this computer: all of them
    without `--aligner openrouter`, none with it (they are then counted as transcribed).
    """
    lines = [line for scene in scenes for line in scene.lines]
    unmatched = sum(1 for line in lines if line.start_ms is None)
    from_record = sum(1 for route in routing.routes if route is not None)
    here = local_voice_scenes
    rest = len(scenes) - from_record - here
    if local:
        here, rest = here + rest, 0
    pieces = [f"{here} aligned locally"] if here or local else []
    if rest or not pieces:
        pieces.append(f"{rest} transcribed")
    return (
        f"OK {len(scenes)} scenes, {len(lines)} lines, {unmatched} unmatched, "
        f"{from_record} from synth record, {', '.join(pieces)}"
    )
