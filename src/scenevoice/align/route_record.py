import hashlib
from pathlib import Path

from scenevoice.align.record_routing import RecordRouting
from scenevoice.align.record_scene import record_scene
from scenevoice.align.scene_timings import SceneTimings
from scenevoice.markup import (
    MarkupError,
    compile_markup,
    parse_markup,
    strip_nodes,
    supports_native_pauses,
)
from scenevoice.synth import (
    RECORD_NAME,
    PlanScene,
    SceneWav,
    WordAlignment,
    check_record_path,
    load_record,
    routes_local,
)
from scenevoice.validation import Violation


def _rerun(ordinal: int, cause: str) -> str:
    return f"{RECORD_NAME} {cause} for scene {ordinal}, re-run synth --scene {ordinal}"


def route_record(
    scenes: list[PlanScene], wavs: list[SceneWav], directory: str | Path
) -> RecordRouting | str:
    """Check 5a: route each scene to the record or to transcription; a one-line FAIL text on failure.

    Offline and silent: NOTEs are flags in the result. Scenes and wavs are in plan order.
    """
    problem = check_record_path(directory)
    if problem is not None:
        return problem.message
    record = load_record(Path(directory))
    if record is None:
        return RecordRouting((None,) * len(scenes), (), True)
    if isinstance(record, Violation):
        return f"{RECORD_NAME} is not a valid synth record"
    entries = {
        entry.ordinal: entry
        for entry in record
        if entry.ordinal in {s.ordinal for s in scenes}
    }
    # Routing keys on the entry's provider: local provider or a record with hosted alignment.
    if not any(routes_local(e) or e.alignment is not None for e in entries.values()):
        return RecordRouting((None,) * len(scenes), (), False)
    routes: list[SceneTimings | None] = []
    mismatched: list[int] = []
    local: list[int] = []
    for scene, wav in zip(scenes, wavs, strict=True):
        entry = entries.get(scene.ordinal)
        if entry is None:
            return _rerun(scene.ordinal, "has no entry")
        if entry.alignment is None and not routes_local(entry):
            routes.append(None)  # Gemini-model entry (alignment null for Gemini and local providers): outcome (d)
            continue
        sha256 = hashlib.sha256(wav.data).hexdigest()
        if entry.sha256 != sha256:
            return _rerun(scene.ordinal, "sha256 differs from the WAV")
        if routes_local(entry):
            routes.append(None)
            local.append(scene.ordinal)
            continue
        assert entry.alignment is not None
        parsed = parse_markup(scene.body)
        if isinstance(parsed, MarkupError):
            return f"scene {scene.ordinal}: {parsed.message}"
        expected_text = (
            compile_markup(parsed, entry.model).text
            if supports_native_pauses(entry.model)
            else strip_nodes(parsed)
        )
        if isinstance(entry.alignment, WordAlignment):
            if entry.alignment.text != expected_text:
                routes.append(None)
                mismatched.append(scene.ordinal)
                continue
        elif "".join(entry.alignment.characters) != expected_text:
            routes.append(None)
            mismatched.append(scene.ordinal)
            continue
        timings = record_scene(scene, sha256, entry.alignment, model=entry.model)
        if isinstance(timings, str):
            return f"{RECORD_NAME} scene {scene.ordinal}: {timings}"
        routes.append(timings)
    return RecordRouting(tuple(routes), tuple(mismatched), False, tuple(local))
