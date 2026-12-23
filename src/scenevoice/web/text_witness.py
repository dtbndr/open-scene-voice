from scenevoice.markup import MarkupError, parse_markup, strip_nodes

from .collapse_text import collapse_text
from .planned_scene import PlannedScene
from .record_item import RecordItem
from .scene_markup import expected_record_text_from_nodes
from .timings_read import TimingsRead


def text_witness(
    scene: PlannedScene, item: RecordItem | None, wav_sha256: str | None, timings: TimingsRead
) -> tuple[bool | None, str | None]:
    """Whether the stored text of a voiced scene still equals the plan body, and that stored text.

    The verdict is True, False, or None with no witness; the text is the witness's own (None with no witness).
    The witness is the record entry's alignment (its joined characters compared against model-aware compiled or
    stripped markup; replaced with stripped spoken text when it matches) and otherwise a FRESH
    `line_timings.json` entry (its sha256 equals the WAV's) whose line texts, joined by a space, equal the
    stripped body with whitespace collapsed. A Gemini scene never aligned has no witness. Invalid markup in
    `scene.body` never raises and falls back to raw `scene.body` comparison and display.
    """
    if item is not None and item.characters is not None:
        parsed = parse_markup(scene.body)
        if isinstance(parsed, MarkupError):
            return item.characters == scene.body, item.characters
        expected = expected_record_text_from_nodes(parsed, item.model)
        if item.characters == expected:
            return True, strip_nodes(parsed)
        return False, item.characters
    entry = timings.entries.get(scene.ordinal) if timings.state == "ok" else None
    if entry is not None and wav_sha256 is not None and entry[0] == wav_sha256:
        parsed = parse_markup(scene.body)
        expected_base = scene.body if isinstance(parsed, MarkupError) else strip_nodes(parsed)
        return entry[1] == collapse_text(expected_base), entry[1]
    return None, None
