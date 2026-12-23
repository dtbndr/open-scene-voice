from collections.abc import Mapping

from .planned_scene import PlannedScene
from .record_read import RecordRead
from .scene_markup import expected_record_text


def listen_scenes(scenes: tuple[PlannedScene, ...], record: RecordRead, hashes: Mapping[int, str]) -> int:
    """The estimated number of scenes `align` would send to transcription: a mirror of align check 5a.

    Every voice counts the same: a scene of a local provider (Piper, Hugging Face TTS, Local HTTP) is transcribed when the caller names
    `--aligner openrouter`, so it is listened like any other scene unless its alignment is usable (paid call without
    confirm: the count is never below what an explicit hosted run sends). With no aligner named the CLI keeps local
    voices local, so the `aligner=None` echo over-estimates on purpose; the web always names the aligner.
    A scene is free only when the record parses, at least one entry for a plan scene has an alignment, and this
    scene's entry has an alignment whose joined characters equal the model-aware compiled or stripped plan body. Every
    other scene counts as listened. With no aligner named the CLI also fails on an aligned entry whose characters
    differ from the model-aware compiled or stripped plan body; that scene still counts as listened, since
    `--aligner openrouter` sends it.
    Where the CLI would fail whatever the aligner (a plan scene with no entry, or an aligned entry whose sha256 differs
    from its WAV's) every scene counts as listened: the documented upper bound, never a refusal.
    """
    total = len(scenes)
    if record.state != "ok":
        return total
    entries = {item.ordinal: item for item in record.items}
    present = [entries[s.ordinal] for s in scenes if s.ordinal in entries]
    if not any(e.characters is not None for e in present):
        return total
    listened = 0
    for scene in scenes:
        entry = entries.get(scene.ordinal)
        if entry is None:
            return total  # The CLI fails (re-run synth --scene N) before any call: keep the upper bound.
        if entry.characters is None:
            listened += 1
            continue
        if scene.ordinal in hashes and entry.sha256 != hashes[scene.ordinal]:
            return total
        expected = expected_record_text(scene.body, entry.model)
        if expected is None or entry.characters != expected or scene.ordinal not in hashes:
            listened += 1
    return listened
