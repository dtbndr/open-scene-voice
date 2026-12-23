from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from scenevoice.markup import SpokenSegment, SynthSegment
from scenevoice.progress import Failure, failure_kind
from scenevoice.synth.audio_dir import AUDIO_DIR
from scenevoice.synth.audio_rel_path import audio_rel_path
from scenevoice.synth.neighbour_texts import neighbour_texts
from scenevoice.synth.pause_stitch import synthesize_segments
from scenevoice.synth.plan_scene import PlanScene
from scenevoice.synth.provider import (
    Provider,
    ProviderAudio,
    ProviderError,
)
from scenevoice.synth.write_wav import write_wav
from scenevoice.validation import Violation


def synth_scenes(
    scenes: Sequence[PlanScene],
    instruction: str | None,
    voice: str,
    out_dir: str | Path,
    provider: Provider,
    progress: Callable[[str], None],
    total: int | None = None,
    *,
    plan: Sequence[PlanScene],
    scene_segments: Mapping[int, tuple[SynthSegment, ...]] | None = None,
    record_hook: Callable[[int, ProviderAudio], str | None] | None = None,
    scene_event: Callable[[str, int, int, str | None, str], None] | None = None,
) -> str | None:
    """Synthesize scenes in plan order; stop at the first failure (written WAVs are kept).

    `out_dir` is DIR; the WAVs are written into `DIR/audio`.
    `plan` is every plan scene; it supplies each request's neighbouring bodies (`scenes` may hold one).
    `total` is the plan scene count shown in progress (default: len(scenes)).
    `record_hook(ordinal, audio)` runs after the WAV is at its final name and before that scene's
    progress line; a returned message stops the run as `scene N: <message>` (that WAV is kept).
    `scene_event(state, ordinal, total, path, message)` is called `started` before the provider call
    (path None) and `done` after the record hook, with the same text `progress` receives.
    Returns None on success or a raw failure message (redaction is the caller's job); every failure is
    a `Failure` carrying its kind and scene.
    """
    write_dir = Path(out_dir) / AUDIO_DIR
    if total is None:
        total = len(scenes)
    stripped_by_ordinal = {s.ordinal: s.body for s in plan}
    for scene in scenes:
        if scene_event is not None:
            scene_event("started", scene.ordinal, total, None, f"scene {scene.ordinal}/{total} started")
        segments = scene_segments.get(scene.ordinal) if scene_segments is not None else None
        if segments is None:
            segments = (SpokenSegment(scene.body),)
        stripped_text = stripped_by_ordinal.get(scene.ordinal, scene.body)
        try:
            previous_text, next_text = neighbour_texts(plan, scene.ordinal)
            result = synthesize_segments(
                segments,
                voice=voice,
                instruction=instruction,
                provider=provider,
                previous_text=previous_text,
                next_text=next_text,
                want_timestamps=True,
                stripped_text=stripped_text,
            )
        except ProviderError as error:
            kind = error.kind or failure_kind("tts", error.status, transport=error.transport)
            return Failure(f"scene {scene.ordinal}: {error}", kind, scene=scene.ordinal, status=error.status)
        if isinstance(result, Violation):
            return Failure(f"scene {scene.ordinal}: {result.message}", "other", scene=scene.ordinal)
        audio = result
        bad = write_wav(write_dir, scene.ordinal, audio.wav)
        if bad is not None:
            return Failure(f"scene {scene.ordinal}: {bad.message}", "other", scene=scene.ordinal)
        if record_hook is not None:
            hooked = record_hook(scene.ordinal, audio)
            if hooked is not None:
                return Failure(f"scene {scene.ordinal}: {hooked}", "other", scene=scene.ordinal)
        path = audio_rel_path(scene.ordinal)
        text = f"scene {scene.ordinal}/{total} written to {path}"
        progress(text)
        if scene_event is not None:
            scene_event("done", scene.ordinal, total, path, text)
    return None
